"""A module that relies on a sibling package import."""

from .constants import DEFAULT_OFFSET


def add_default_offset(value: int) -> int:
    """Add the package's configured offset to an integer."""
    return value + DEFAULT_OFFSET
