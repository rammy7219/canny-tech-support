"""Pulls plain text out of Apple's message and note formats."""

import zlib

MAX_NOTE_BYTES = 64 * 1024 * 1024


def attributed_body_text(blob: bytes | None) -> str:
    """Text of a message stored as a 'typedstream' (iOS 16 and later often leave the text column empty)."""
    if not blob:
        return ""
    start = blob.find(b"NSString")
    marker = blob.find(b"+", start) if start >= 0 else -1
    if marker < 0:
        return ""
    pos = marker + 1
    prefix = blob[pos:pos + 1]
    width = {b"\x81": 2, b"\x82": 4}.get(prefix, 0)
    if width:
        size = int.from_bytes(blob[pos + 1:pos + 1 + width], "little")
        pos += 1 + width
    else:
        size = prefix[0] if prefix else 0
        pos += 1
    return blob[pos:pos + size].decode("utf-8", "replace")


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, pos
        shift += 7


def _field(data: bytes, wanted: int) -> bytes:
    """First length-delimited protobuf field with the given number, or b''."""
    pos = 0
    while pos < len(data):
        key, pos = _varint(data, pos)
        number, wire = key >> 3, key & 7
        if wire == 0:
            _, pos = _varint(data, pos)
        elif wire == 1:
            pos += 8
        elif wire == 5:
            pos += 4
        elif wire == 2:
            size, pos = _varint(data, pos)
            if number == wanted:
                return data[pos:pos + size]
            pos += size
        else:
            raise ValueError("unexpected note format")
    return b""


def note_text(blob: bytes | None) -> str:
    """Text of an Apple Notes note: gzipped protobuf, document(2) > note(3) > text(2)."""
    if not blob:
        return ""
    data = zlib.decompressobj(31).decompress(blob, MAX_NOTE_BYTES)
    return _field(_field(_field(data, 2), 3), 2).decode("utf-8", "replace").replace("\ufffc", "[attachment]")
