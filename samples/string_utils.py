"""String utilities demo with a class and mock-worthy calls."""

from __future__ import annotations

import os


def normalized_slug(value: str) -> str:
    """Create a simple lowercase hyphenated slug."""
    words = value.strip().lower().split()
    return "-".join(words)


def read_config_value(key: str) -> str:
    """Read a configuration value from environment variables."""
    value = os.getenv(key, "")
    if not value:
        raise ValueError(f"Missing required config key: {key}")
    return value.strip()


class TextProcessor:
    """Stateful text processor with upper/lower/title transformations."""

    def __init__(self, prefix: str = "") -> None:
        self.prefix = prefix

    def process(self, text: str, mode: str = "lower") -> str:
        """Apply transformation to *text*.

        Args:
            text: input string.
            mode: 'lower', 'upper', or 'title'.

        Raises:
            ValueError: if mode is not recognized.
        """
        if mode not in ("lower", "upper", "title"):
            raise ValueError(f"Unknown mode: {mode!r}")
        transformed = text.lower() if mode == "lower" else text.upper() if mode == "upper" else text.title()
        return f"{self.prefix}{transformed}" if self.prefix else transformed

    def word_count(self, text: str) -> int:
        """Return number of words in *text*."""
        return len(text.split())
