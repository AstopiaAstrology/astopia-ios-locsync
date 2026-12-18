"""Validate iOS printf arguments and normalize Android object placeholders."""

import re


_TOKEN = re.compile(
    r"%%"
    r"|%(?:(?P<position>[0-9]+)\$)?(?P<conversion>lld|ld|lu|(?:\.[0-9]+)?f|[@diuxcs])"
    r"|%[0-9]+\$"
)
_ICU = re.compile(r"\{\s*(?:[^\W\d]\w*|[0-9]+)\s*(?:\}|,)")


class ArgumentMismatch(ValueError):
    """Both strings use valid printf syntax but require different arguments."""


def signature(text: str) -> dict[int, str]:
    """Return the printf conversion type for each one-based argument position."""
    if _ICU.search(text):
        raise ValueError("ICU placeholders are not valid iOS printf arguments")

    arguments: dict[int, str] = {}
    positional: bool | None = None
    for match in _TOKEN.finditer(text):
        if match[0] == "%%":
            continue
        conversion = match["conversion"]
        index = match["position"]
        numbered = index is not None
        position = int(index) if numbered else len(arguments) + 1
        if conversion is None or position == 0:
            raise ValueError(f"invalid positional placeholder {match[0]!r}")
        if conversion == "s":
            raise ValueError(f"Android placeholder {match[0]!r} is invalid. Use an iOS object placeholder.")

        if positional is not None and positional != numbered:
            raise ValueError("format mixes positional and sequential placeholders")
        positional = numbered

        kind = "f" if conversion.startswith(".") else conversion
        previous = arguments.setdefault(position, kind)
        if previous != kind:
            raise ValueError(f"argument {position} has conflicting types {previous!r} and {kind!r}")
    return arguments


def validate_translation(source: str, translation: str) -> None:
    expected = signature(source)
    actual = signature(translation)
    if expected != actual:
        raise ArgumentMismatch(f"printf argument mismatch: expected {expected}, got {actual}")


def convert_android_placeholders(text: str) -> str:
    """Replace Android %s and %N$s for pull, preserving other text and percent escapes."""
    return _TOKEN.sub(
        lambda match: match[0][:-1] + "@" if match["conversion"] == "s" else match[0],
        text,
    )
