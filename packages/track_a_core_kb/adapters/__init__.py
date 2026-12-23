# SPDX-License-Identifier: MIT
"""Phase 1 locked 3+1 mechanical genre adapters & open plug-in registry."""

from __future__ import annotations

from .base import (
    AdapterRegistry,
    NormalizedAdapterSource,
    coerce_adapter_source,
    make_card_and_probe,
)
from .generic_fallback import GenericFallbackAdapter
from .nat_standard import NatStandardAdapter
from .sds_16sec import CN_SDS_STATUTORY_BASIS, Sds16SecAdapter, is_valid_cas_number
from .statute_law import StatuteLawAdapter


def build_default_adapter_registry() -> AdapterRegistry:
    reg = AdapterRegistry()
    reg.register(Sds16SecAdapter())
    reg.register(StatuteLawAdapter())
    reg.register(NatStandardAdapter())
    reg.register(GenericFallbackAdapter())
    return reg


__all__ = [
    "CN_SDS_STATUTORY_BASIS",
    "AdapterRegistry",
    "GenericFallbackAdapter",
    "NatStandardAdapter",
    "NormalizedAdapterSource",
    "Sds16SecAdapter",
    "StatuteLawAdapter",
    "build_default_adapter_registry",
    "coerce_adapter_source",
    "is_valid_cas_number",
    "make_card_and_probe",
]
