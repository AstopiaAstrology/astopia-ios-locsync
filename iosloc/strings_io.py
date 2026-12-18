"""Read and write UTF-8 Apple .strings files."""

from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import re
import tempfile


_TRIVIA = re.compile(r"(?:\s+|//[^\r\n]*|/\*[\s\S]*?\*/)*")
_QUOTED = re.compile(r'"(?:[^"\\]|\\[\s\S])*"')
_EQUALS = re.compile("=")
_SEMICOLON = re.compile(";")
_ESCAPE = re.compile(r"(?:\\U[0-9A-Fa-f]{4})+|\\[\s\S]")
_DECODE = {r'\"': '"', r"\'": "'", r"\\": "\\", r"\n": "\n", r"\t": "\t", r"\r": "\r"}
_ENCODE = str.maketrans({character: escape for escape, character in _DECODE.items() if character != "'"})


@dataclass
class StringsFile:
    header: str
    messages: dict[str, str]


def _decode(escape_match: re.Match[str]) -> str:
    escape = escape_match[0]
    if escape in _DECODE:
        return _DECODE[escape]
    if escape.startswith(r"\U") and len(escape) > 2:
        return bytes.fromhex(escape.replace(r"\U", "")).decode("utf-16-be")
    raise ValueError(f"unsupported escape {escape!r}")


def load(path: str | Path, *, allow_duplicate_keys: bool = False) -> StringsFile:
    text = Path(path).read_bytes().decode("utf-8-sig")
    offset = _TRIVIA.match(text).end()
    header = text[:offset].rstrip()
    messages = {}

    def error(position: int, message: str) -> ValueError:
        line = text.count("\n", 0, position) + 1
        return ValueError(f"{path}:{line}: {message}")

    def take(pattern: re.Pattern[str], expected: str) -> re.Match[str]:
        nonlocal offset
        match = pattern.match(text, offset)
        if match is None:
            raise error(offset, f"expected {expected}")
        offset = _TRIVIA.match(text, match.end()).end()
        return match

    def read_string(expected: str) -> str:
        token = take(_QUOTED, expected)
        try:
            return _ESCAPE.sub(_decode, token[0][1:-1])
        except ValueError as exc:
            raise error(token.start(), str(exc)) from exc

    while offset < len(text):
        key_start = offset
        key = read_string("a quoted key")
        take(_EQUALS, "'='")
        value = read_string("a quoted value")
        take(_SEMICOLON, "';'")
        if not allow_duplicate_keys and key in messages:
            raise error(key_start, f"duplicate key {key!r}")
        messages[key] = value

    return StringsFile(header, messages)


def write(path: str | Path, messages: Mapping[str, str], *, header: str = "") -> None:
    """Write entries in the supplied mapping's order, retaining its source header."""
    if _TRIVIA.match(header).end() != len(header):
        raise ValueError("the header must contain only comments or whitespace")

    header = header.rstrip()
    lines = [header] if header else []
    lines.extend(f'"{key.translate(_ENCODE)}" = "{value.translate(_ENCODE)}";' for key, value in messages.items())
    text = "\n".join(lines) + "\n" if lines else ""
    data = text.encode("utf-8")

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
