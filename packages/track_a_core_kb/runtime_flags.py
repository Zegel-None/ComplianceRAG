# SPDX-License-Identifier: MIT
"""Runtime environment switches, anti-cheat real-engine guard, and Win32 Job Object helpers."""

from __future__ import annotations

import ctypes
import functools
import os
import subprocess
import sys
from ctypes import wintypes
from typing import Literal

HardwareProfileName = Literal["16gb_uma", "8gb_dgpu", "16gb_dgpu"]

CREATE_NO_WINDOW_FLAG = 0x08000000 if os.name == "nt" else 0
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS = 9


def require_real_engines() -> bool:
    """Return True when `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1` enforces zero silent fallback."""
    return os.environ.get("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "0").strip().lower() in ("1", "true", "yes")


def force_cpu_only() -> bool:
    """Return True when `COMPLIANCE_RAG_FORCE_CPU=1` (or an explicit `cpu_*` retrieval profile) disables CUDA inference."""
    if os.environ.get("COMPLIANCE_RAG_FORCE_CPU", "0").strip().lower() in ("1", "true", "yes"):
        return True
    prof = os.environ.get("COMPLIANCE_RAG_RETRIEVAL_PROFILE", "").strip().lower()
    return prof in ("cpu_lexical", "cpu_dense")


@functools.lru_cache(maxsize=1)
def probe_nvidia_cuda_available() -> tuple[bool, str]:
    """Detect whether an NVIDIA CUDA GPU is available via `nvidia-smi` (cached once per process)."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            timeout=4.0,
            check=False,
            creationflags=CREATE_NO_WINDOW_FLAG,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return False, ""
    if proc.returncode != 0:
        return False, ""
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    first = out.splitlines()[0].strip() if out else ""
    return (bool(first), first)


def get_hardware_profile() -> HardwareProfileName:
    """Resolve `COMPLIANCE_RAG_HARDWARE_PROFILE` (default `'8gb_dgpu'`)."""
    raw = os.environ.get("COMPLIANCE_RAG_HARDWARE_PROFILE", "8gb_dgpu").strip().lower()
    if raw in ("16gb_uma", "8gb_dgpu", "16gb_dgpu"):
        return raw  # type: ignore[return-value]
    if require_real_engines() and raw:
        raise ValueError(f"Invalid COMPLIANCE_RAG_HARDWARE_PROFILE={raw!r}; expected 16gb_uma, 8gb_dgpu, or 16gb_dgpu")
    return "8gb_dgpu"


def get_retrieval_profile_override() -> str | None:
    """Return explicit `COMPLIANCE_RAG_RETRIEVAL_PROFILE` (`cpu_lexical` / `cpu_dense` / `gpu_dense`) if configured."""
    raw = os.environ.get("COMPLIANCE_RAG_RETRIEVAL_PROFILE", "").strip().lower()
    if not raw:
        return None
    if raw not in ("cpu_lexical", "cpu_dense", "gpu_dense"):
        raise ValueError(
            f"Invalid COMPLIANCE_RAG_RETRIEVAL_PROFILE={raw!r}; expected 'cpu_lexical', 'cpu_dense', or 'gpu_dense'"
        )
    return raw


def normalize_openai_base_url(raw_url: str | None) -> str | None:
    """Normalize an endpoint or base URL (stripping trailing `/v1/embeddings`, `/v1/rerank`, `/rerank`, `/v1`)."""
    if raw_url is None:
        return None
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        return None
    for suffix in ("/v1/embeddings", "/embeddings", "/v1/rerank", "/rerank", "/v1"):
        if cleaned.lower().endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip("/")
            break
    return cleaned or None


if sys.platform == "win32":

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]


def bind_process_to_kill_on_close_job(proc_handle_int: int) -> int | None:
    """Attach a child process handle to a Win32 Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`."""
    if sys.platform != "win32":
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    hjob = k32.CreateJobObjectW(None, None)
    if not hjob:
        if require_real_engines():
            raise OSError(f"CreateJobObjectW failed: win32_err={ctypes.get_last_error()}")
        return None

    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = k32.SetInformationJobObject(
        hjob,
        JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        err = ctypes.get_last_error()
        k32.CloseHandle(hjob)
        if require_real_engines():
            raise OSError(f"SetInformationJobObject failed: win32_err={err}")
        return None

    assigned = k32.AssignProcessToJobObject(hjob, wintypes.HANDLE(proc_handle_int))
    if not assigned:
        err = ctypes.get_last_error()
        k32.CloseHandle(hjob)
        if require_real_engines():
            raise OSError(f"AssignProcessToJobObject failed: win32_err={err}")
        return None
    return int(hjob)


def close_job_handle(job_handle: int | None) -> None:
    """Close an open Win32 Job Object handle."""
    if sys.platform == "win32" and job_handle:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle(wintypes.HANDLE(job_handle))
