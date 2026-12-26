"""Sanitize plain diagnostics and JSON embedded in CLI and server output."""

import json
import re

_MASK = "[REDACTED]"
_FIELD = r"(?:password|passphrase|secret|token|credential|api[_-]?key|\bauthorization)"
_SENSITIVE = re.compile(_FIELD + "$", re.IGNORECASE)
_LABEL = _FIELD + r"""["']?\s*[:=]\s*"""
_BEFORE_JSON = re.compile(_LABEL + r"\Z", re.IGNORECASE)
_ASSIGNMENT = re.compile(
    rf"""(?ix)
    ({_LABEL})
    ("(?:\\.|[^"\\])*"|'[^']*'|[^\s&,"'<>}}\]]+)
    """
)
# Consume raw Authorization lines before looking for JSON inside their values.
_FRAGMENT = re.compile(
    r'((?<![?&])\bauthorization[ \t]*[:=][ \t]*)[^\r\n]+|[\[{]|"(?=\s*[\[{])',
    re.IGNORECASE,
)
_DECODER = json.JSONDecoder()


def _plain(text: str, token: str | None) -> str:
    # Some loggers escape a JSON message without its outer string quotes.
    if r"\"" in text:
        line = text.rstrip("\r\n")
        try:
            decoded = json.loads(f'"{line}"')
        except json.JSONDecodeError:
            pass
        else:
            clean = redact(decoded, token)
            if clean != decoded:
                return json.dumps(clean)[1:-1] + text[len(line) :]
    text = re.sub(r"(?i)(Bearer\s+)[^\s\"'<>]+", r"\1[REDACTED]", text)
    text = re.sub(r"(://)[^\s/@]+@", r"\1[REDACTED]@", text)
    return _ASSIGNMENT.sub(
        lambda m: m[1] + ('"[REDACTED]"' if '"' in m[1] or m[2][0] == '"' else _MASK),
        text,
    )


def _structured(value, token):
    if isinstance(value, dict):
        return {
            key: _MASK if _SENSITIVE.search(key) else _structured(item, token)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_structured(item, token) for item in value]
    if isinstance(value, str):
        return redact(value, token)
    return value


def redact(text: str, token: str | None) -> str:
    if token:
        text = text.replace(token, _MASK)

    # Decode one JSON fragment at a time. A diagnostic can contain a prefix,
    # a serialized exception in a string field, and more text after the object.
    parts = []
    start = cursor = 0
    while match := _FRAGMENT.search(text, cursor):
        if match[1]:
            parts.append(_plain(text[start : match.start()], token))
            parts.append(match[1] + _MASK)
            start = cursor = match.end()
            continue
        try:
            value, end = _DECODER.raw_decode(text, match.start())
        except json.JSONDecodeError:
            cursor = match.end()
            continue
        prefix = text[start : match.start()]
        parts.append(_plain(prefix, token))
        fragment = text[match.start() : end]
        if _BEFORE_JSON.search(prefix):
            fragment = _MASK
        else:
            clean = _structured(value, token)
            if clean != value:
                fragment = json.dumps(clean, indent=2 if "\n" in fragment else None)
        parts.append(fragment)
        start = cursor = end
    parts.append(_plain(text[start:], token))
    return "".join(parts)
