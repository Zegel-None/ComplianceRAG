# SPDX-License-Identifier: MIT
"""Deterministic Pint physical unit conversion & metric reference helper.

REDLINE: Pint is strictly limited to pure physical dimensionality conversions.
Converting volume/molar ratio (ppm, ppb, %) <-> mass concentration (mg/m³, ug/m³)
without explicit temperature, pressure, AND molecular weight is strictly forbidden.
"""

from __future__ import annotations

import re

import pint

_UREG: pint.UnitRegistry = pint.UnitRegistry()

_RATIO_UNITS = {"ppm", "ppb", "%", "percent", "permille"}
_MASS_CONC_UNITS = {"mg/m3", "mg/m³", "mg/m^3", "ug/m3", "ug/m³", "μg/m³", "µg/m³", "g/m3", "g/m³"}

_UNIT_EXPRESSION_MAP: dict[str, str] = {
    "ft": "foot",
    "feet": "foot",
    "in": "inch",
    "inch": "inch",
    "inches": "inch",
    "m": "meter",
    "mm": "millimeter",
    "cm": "centimeter",
    "km": "kilometer",
    "cfm": "foot ** 3 / minute",
    "m3/h": "meter ** 3 / hour",
    "m³/h": "meter ** 3 / hour",
    "m3/s": "meter ** 3 / second",
    "fpm": "foot / minute",
    "ft/min": "foot / minute",
    "m/s": "meter / second",
    "psi": "psi",
    "kpa": "kilopascal",
    "kPa": "kilopascal",
    "mpa": "megapascal",
    "MPa": "megapascal",
    "pa": "pascal",
    "Pa": "pascal",
    "bar": "bar",
    "lb": "pound",
    "lbs": "pound",
    "kg": "kilogram",
    "g": "gram",
    "mg": "milligram",
    "gal": "gallon",
    "L": "liter",
    "l": "liter",
    "mL": "milliliter",
    "degF": "degF",
    "°F": "degF",
    "degC": "degC",
    "°C": "degC",
    "℃": "degC",
    "h": "hour",
    "hr": "hour",
    "min": "minute",
    "s": "second",
    "ppm": "ppm",
    "ppb": "ppb",
    "mg/m3": "milligram / meter ** 3",
    "mg/m³": "milligram / meter ** 3",
}

# Deterministic imperial -> SI metric bracket annotation targets (never touches ppm / mg/m³)
_IMPERIAL_SPAN_RE = re.compile(
    r"(?P<num>-?\d+(?:\.\d+)?)\s*(?P<unit>cfm|fpm|ft/min|psi|inches|inch|feet|ft|gal|lbs|lb|°F)\b",
    re.IGNORECASE,
)
_IMPERIAL_TARGET_SI: dict[str, tuple[str, str]] = {
    "cfm": ("m3/h", "m³/h"),
    "fpm": ("m/s", "m/s"),
    "ft/min": ("m/s", "m/s"),
    "psi": ("kPa", "kPa"),
    "ft": ("m", "m"),
    "feet": ("m", "m"),
    "inch": ("mm", "mm"),
    "inches": ("mm", "mm"),
    "gal": ("L", "L"),
    "lb": ("kg", "kg"),
    "lbs": ("kg", "kg"),
    "°f": ("°C", "°C"),
}


class DimensionalityConversionForbiddenError(ValueError):
    """Raised when attempting forbidden non-physical conversions such as ppm <-> mg/m³."""


def _norm_unit_token(u: str) -> str:
    s = u.strip()
    low = s.lower()
    if low in _RATIO_UNITS:
        return low
    if low in {x.lower() for x in _MASS_CONC_UNITS}:
        return low
    return s


def convert_pure_physical_unit(value: float, src_unit: str, dst_unit: str) -> float:
    """Deterministically convert pure physical quantities of identical physical dimensionality."""
    s_tok = _norm_unit_token(src_unit)
    d_tok = _norm_unit_token(dst_unit)
    if (s_tok in _RATIO_UNITS and d_tok in {x.lower() for x in _MASS_CONC_UNITS}) or (
        d_tok in _RATIO_UNITS and s_tok in {x.lower() for x in _MASS_CONC_UNITS}
    ):
        raise DimensionalityConversionForbiddenError(
            f"Forbidden gas concentration conversion {src_unit!r} -> {dst_unit!r} without T, P, and molecular weight"
        )

    src_expr = _UNIT_EXPRESSION_MAP.get(src_unit.strip()) or _UNIT_EXPRESSION_MAP.get(src_unit.strip().lower()) or src_unit.strip()
    dst_expr = _UNIT_EXPRESSION_MAP.get(dst_unit.strip()) or _UNIT_EXPRESSION_MAP.get(dst_unit.strip().lower()) or dst_unit.strip()
    try:
        q_src = _UREG.Quantity(float(value), src_expr)
        q_dst = q_src.to(dst_expr)
    except pint.DimensionalityError as exc:
        raise DimensionalityConversionForbiddenError(
            f"Incompatible physical dimensions: {src_unit!r} -> {dst_unit!r}"
        ) from exc
    return float(q_dst.magnitude)


def append_metric_reference_brackets(text: str) -> str:
    """Append deterministic metric reference brackets (e.g. '100 cfm [≈ 169.9 m³/h]') to imperial quantities."""
    def _repl(m: re.Match[str]) -> str:
        raw_span = m.group(0)
        num_val = float(m.group("num"))
        u_raw = m.group("unit")
        target = _IMPERIAL_TARGET_SI.get(u_raw.lower())
        if not target:
            return raw_span
        dst_code, dst_label = target
        src_key = "°F" if u_raw.lower() == "°f" else u_raw.lower()
        si_val = convert_pure_physical_unit(num_val, src_key, dst_code)
        formatted = f"{si_val:.3g}" if abs(si_val) < 10 else f"{si_val:.2f}".rstrip("0").rstrip(".")
        return f"{raw_span} [≈ {formatted} {dst_label}]"

    return _IMPERIAL_SPAN_RE.sub(_repl, text)
