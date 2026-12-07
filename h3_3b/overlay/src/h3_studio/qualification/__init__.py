"""Typed qualification authority used by the Tier-2 readiness harness."""

from h3_studio.qualification.authority import (
    RealPredecessorAuthority,
    SeedScopePolicy,
    validate_real_predecessor_authority,
)

__all__ = [
    "RealPredecessorAuthority",
    "SeedScopePolicy",
    "validate_real_predecessor_authority",
]
