"""Sanitize plain diagnostics and JSON embedded in CLI and server output."""

import json
import re

_MASK = "[REDACTED]"
_MAX_DEPTH = 64
_MAX_RECORD_BYTES = 64 * 1024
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
# An embedded object or array can have several layers of string escaping.
_AUTH_LABEL = r"(?<![?&])\bauthorization[ \t]*[:=][ \t]*"
_STREAM_AUTH = re.compile(_AUTH_LABEL.encode(), re.IGNORECASE)
_FRAGMENT = re.compile(
    rf"({_AUTH_LABEL})[^\r\n]+" r'|[\[{]|"(?=\s*(?:[\[{]|\\"))',
    re.IGNORECASE,
)
_DECODER = json.JSONDecoder()
_JSON_START = re.compile(rb'[\[{](?=\s*(?:$|["\[{\d-]|true|false|null))')


def _serialized_line(line: bytes) -> bool:
    # Some loggers omit the outer quotes of a JSON string.
    if not line.lstrip().startswith(b'"'):
        if b'\\"' not in line:
            return False
        line = b'"' + line.rstrip(b"\r\n") + b'"'
    try:
        json.loads(line)
    except ValueError:
        return False
    return True


def diagnostic_records(stream):
    """Yield complete lines or JSON records for redaction, never partial values."""
    pending = bytearray()
    depth = start = 0
    quoted = escaped = discard = False
    while line := stream.readline(_MAX_RECORD_BYTES + 1):
        previous = len(pending)
        if previous + len(line) > _MAX_RECORD_BYTES:
            discard = True
        # Let the redactor inspect complete strings before counting brackets
        # that may be part of the message.
        if not depth and not discard and _serialized_line(line):
            yield line.decode("utf-8", errors="replace")
            continue
        if not discard:
            pending.extend(line)
        # Keep tracking delimiters even after dropping an oversized record.
        # Its remaining lines may still contain values from earlier keys.
        for offset, char in enumerate(line):
            if quoted:
                if escaped:
                    escaped = False
                elif char == ord("\\"):
                    escaped = True
                elif char == ord('"'):
                    quoted = False
            elif depth and char == ord('"'):
                quoted = True
            elif not depth and char in b"aA" and _STREAM_AUTH.match(line, offset):
                break
            elif char in b"[{" and (depth or _JSON_START.match(line, offset)):
                if not depth:
                    start = previous + offset
                depth += 1
                if depth > _MAX_DEPTH:
                    discard = True
            elif depth and char in b"]}":
                depth -= 1
                if not depth and not discard and start < previous:
                    # A malformed record cannot safely fall back to line-by-line
                    # redaction: header names and values may be on separate lines.
                    try:
                        json.loads(pending[start : previous + offset + 1])
                    except ValueError, RecursionError:
                        discard = True
        if discard:
            pending.clear()
        if depth or (len(line) > _MAX_RECORD_BYTES and not line.endswith(b"\n")):
            continue
        yield _MASK + "\n" if discard else pending.decode("utf-8", errors="replace")
        pending.clear()
        discard = False
    if pending or discard:
        yield _MASK + "\n"


def _plain(text: str) -> str:
    text = re.sub(r"(?i)(Bearer\s+)[^\s\"'<>]+", r"\1[REDACTED]", text)
    text = re.sub(r"(://)[^\s/@]+@", r"\1[REDACTED]@", text)
    return _ASSIGNMENT.sub(
        lambda m: m[1] + ('"[REDACTED]"' if '"' in m[1] or m[2][0] == '"' else _MASK),
        text,
    )


def _structured(value, token, depth, *, field=""):
    if depth >= _MAX_DEPTH or _SENSITIVE.search(field):
        return _MASK
    if isinstance(value, dict):
        return {
            key: _structured(item, token, depth + 1, field=key)
            for key, item in value.items()
        }
    if isinstance(value, list):
        headers = field.casefold() == "headers"
        clean = []
        for item in value:
            match item:
                case [str(name), data] if headers:
                    clean.append(
                        [name, _structured(data, token, depth + 1, field=name)]
                    )
                case _:
                    clean.append(_structured(item, token, depth + 1))
        return clean
    if isinstance(value, str):
        return redact(value, token, depth=depth, field=field)
    return value


def redact(text: str, token: str | None, *, depth: int = 0, field: str = "") -> str:
    if depth >= _MAX_DEPTH:
        return _MASK
    if token:
        text = text.replace(token, _MASK)

    # Some loggers omit the outer quotes of an escaped message. Decode those
    # lines before scanning fragments, keeping multiline JSON elsewhere intact.
    if r"\"" not in text:
        return _fragments(text, token, depth, field)
    parts = []
    start = 0
    for line in re.finditer(r"[^\r\n]+", text):
        if r"\"" not in line[0]:
            continue
        try:
            decoded = json.loads(f'"{line[0]}"')
        except json.JSONDecodeError:
            continue
        parts.append(_fragments(text[start : line.start()], token, depth, field))
        clean = redact(decoded, token, depth=depth + 1, field=field)
        parts.append(json.dumps(clean)[1:-1] if clean != decoded else line[0])
        start = line.end()
    parts.append(_fragments(text[start:], token, depth, field))
    return "".join(parts)


def _fragments(text, token, depth, field):
    # A serialized string may itself contain a whole HTTP header. Keep the
    # closing quote outside the header and preserve the original encoding depth.
    stripped = text.strip()
    if stripped.startswith('"') and stripped.endswith('"'):
        try:
            value = json.loads(stripped)
        except json.JSONDecodeError:
            pass
        else:
            clean = redact(value, token, depth=depth + 1, field=field)
            if clean != value:
                return text.replace(stripped, json.dumps(clean), 1)
            return text

    # Decode one JSON fragment at a time. A diagnostic can contain a prefix,
    # a serialized exception in a string field, and more text after the object.
    parts = []
    start = cursor = 0
    while match := _FRAGMENT.search(text, cursor):
        if match[1]:
            parts.append(_plain(text[start : match.start()]))
            parts.append(match[1] + _MASK)
            start = cursor = match.end()
            continue
        try:
            value, end = _DECODER.raw_decode(text, match.start())
        except RecursionError:
            # The decoder cannot establish the boundary of this fragment.
            return json.dumps(_MASK) + text[len(text.rstrip("\r\n")) :]
        except json.JSONDecodeError:
            cursor = match.end()
            continue
        prefix = text[start : match.start()]
        parts.append(_plain(prefix))
        fragment = text[match.start() : end]
        if _BEFORE_JSON.search(prefix):
            fragment = _MASK
        else:
            clean = _structured(value, token, depth + 1, field=field)
            if clean != value:
                fragment = json.dumps(clean, indent=2 if "\n" in fragment else None)
        parts.append(fragment)
        start = cursor = end
    parts.append(_plain(text[start:]))
    return "".join(parts)
