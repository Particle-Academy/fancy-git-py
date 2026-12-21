"""The PHP semantics that decide what this package answers."""

from __future__ import annotations

_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def trim(value: str) -> str:
    """PHP's `trim()`: these six characters, not Unicode white space."""
    return value.strip(" \t\n\r\0\x0b")


def lower(value: str) -> str:
    """PHP's `strtolower()`: ASCII only."""
    return value.translate(_ASCII_LOWER)


def falsy(value: str) -> bool:
    """Whether PHP's `?:` skips this string. The string "0" is falsy there."""
    return value in ("", "0")
