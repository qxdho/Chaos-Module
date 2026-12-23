#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Host tests for the Chaos recovery package header (no firmware required).

The authoritative layout lives in docs/RECOVERY-PROTOCOL.md, in the
machine-readable RECOVERY-PKG-LAYOUT / RECOVERY-FILE-ENTRY-LAYOUT blocks.
These tests re-declare the layout, build/parse headers, and fail if the doc
drifts from the constants here.

Run from projects/Chaos-Module:
    python tools/test_recovery_header.py
"""

from __future__ import annotations

import hashlib
import re
import struct
import sys
import zlib
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "RECOVERY-PROTOCOL.md"

MAGIC = b"CRP1"
MAGIC_U32 = 0x31505243
VERSION = 1
HEADER_SIZE = 128
ENTRY_SIZE = 80
MAX_FILES = 16
MAX_PACKAGE = 8 * 1024 * 1024

FLAG_SIGNED = 0x01
FLAG_COMPRESSED = 0x02
FLAG_AB_REQUIRED = 0x04
FLAGS_V1 = FLAG_AB_REQUIRED

SLOT_A = 0
SLOT_B = 1
SLOT_AUTO = 0xFF

V1_FILES = ("chaos_link.ko", "sup.ko")

# (name, offset, size, kind); offsets are the external contract.
HEADER_FIELDS = (
    ("magic", 0x00, 4, "magic"),
    ("version", 0x04, 2, "u16"),
    ("header_size", 0x06, 2, "u16"),
    ("flags", 0x08, 4, "u32"),
    ("header_crc32", 0x0C, 4, "crc"),
    ("device", 0x10, 8, "ascii"),
    ("firmware", 0x18, 16, "ascii"),
    ("target_id", 0x28, 24, "ascii"),
    ("payload_offset", 0x40, 4, "u32"),
    ("payload_length", 0x44, 4, "u32"),
    ("payload_sha256", 0x48, 32, "hash"),
    ("signature_offset", 0x68, 4, "u32"),
    ("signature_length", 0x6C, 2, "u16"),
    ("ab_slot", 0x6E, 1, "u8"),
    ("slot_policy", 0x6F, 1, "u8"),
    ("file_table_offset", 0x70, 4, "u32"),
    ("file_table_count", 0x74, 2, "u16"),
    ("file_entry_size", 0x76, 2, "u16"),
    ("total_size", 0x78, 4, "u32"),
    ("reserved", 0x7C, 4, "u32"),
)

FILE_FIELDS = (
    ("path", 0x00, 40, "path"),
    ("file_offset", 0x28, 4, "u32"),
    ("file_length", 0x2C, 4, "u32"),
    ("sha256", 0x30, 32, "hash"),
)

OFF = {name: off for name, off, _size, _kind in HEADER_FIELDS}
SIZE = {name: size for name, _off, size, _kind in HEADER_FIELDS}
ENTRY_OFF = {name: off for name, off, _size, _kind in FILE_FIELDS}


class Reject(ValueError):
    """Raised when a header/table violates the v1 contract."""


def u16(buf: bytearray, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def u32(buf: bytearray, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def put_u16(buf: bytearray, off: int, value: int) -> None:
    struct.pack_into("<H", buf, off, value)


def put_u32(buf: bytearray, off: int, value: int) -> None:
    struct.pack_into("<I", buf, off, value)


def align4(value: int) -> int:
    return (value + 3) & ~3


def header_crc32(header: bytes) -> int:
    """CRC over [0,0x0C) + [0x10,0x80), with the CRC field treated as zero."""
    if len(header) < HEADER_SIZE:
        raise Reject("header truncated before CRC")
    return zlib.crc32(header[0:0x0C] + b"\x00" * 4 + header[0x10:HEADER_SIZE]) & 0xFFFFFFFF


def _ascii_field(name: str, value: str) -> bytes:
    raw = value.encode("ascii")
    width = SIZE[name]
    if len(raw) >= width:
        raise Reject(f"{name} needs NUL within {width} bytes")
    return raw + b"\x00" * (width - len(raw))


def build_header(
    *,
    payload_length: int = 1024,
    payload_sha: bytes | None = None,
    count: int = 2,
    device: str = "10p",
    firmware: str = "3.101.043",
    target: str = "10p-3.101.043",
    flags: int = FLAGS_V1,
    slot: int = SLOT_AUTO,
    policy: int = 1,
    signature_offset: int = 0,
    signature_length: int = 0,
    payload_offset: int | None = None,
    total_size: int | None = None,
) -> bytearray:
    table_size = count * ENTRY_SIZE
    if payload_offset is None:
        payload_offset = align4(HEADER_SIZE + table_size)
    if total_size is None:
        total_size = payload_offset + payload_length
    if total_size < HEADER_SIZE:
        total_size = HEADER_SIZE

    buf = bytearray(total_size)
    buf[0:4] = MAGIC
    put_u16(buf, OFF["version"], VERSION)
    put_u16(buf, OFF["header_size"], HEADER_SIZE)
    put_u32(buf, OFF["flags"], flags)
    buf[OFF["device"]:OFF["device"] + SIZE["device"]] = _ascii_field("device", device)
    buf[OFF["firmware"]:OFF["firmware"] + SIZE["firmware"]] = _ascii_field("firmware", firmware)
    buf[OFF["target_id"]:OFF["target_id"] + SIZE["target_id"]] = _ascii_field("target_id", target)
    put_u32(buf, OFF["payload_offset"], payload_offset)
    put_u32(buf, OFF["payload_length"], payload_length)
    if payload_sha is None:
        payload_sha = hashlib.sha256(b"x" * payload_length).digest()
    if len(payload_sha) != 32:
        raise ValueError("payload_sha must be 32 bytes")
    buf[OFF["payload_sha256"]:OFF["payload_sha256"] + 32] = payload_sha
    put_u32(buf, OFF["signature_offset"], signature_offset)
    put_u16(buf, OFF["signature_length"], signature_length)
    buf[OFF["ab_slot"]] = slot
    buf[OFF["slot_policy"]] = policy
    put_u32(buf, OFF["file_table_offset"], HEADER_SIZE)
    put_u16(buf, OFF["file_table_count"], count)
    put_u16(buf, OFF["file_entry_size"], ENTRY_SIZE)
    put_u32(buf, OFF["total_size"], total_size)
    put_u32(buf, OFF["reserved"], 0)
    put_u32(buf, OFF["header_crc32"], header_crc32(bytes(buf)))
    return buf


def _read_ascii(buf: bytes, name: str) -> str:
    start = OFF[name]
    raw = buf[start:start + SIZE[name]]
    nul = raw.find(b"\x00")
    if nul < 0:
        raise Reject(f"{name} not NUL terminated")
    value = raw[:nul]
    if any(b < 0x20 or b > 0x7E for b in value):
        raise Reject(f"{name} not printable ASCII")
    return value.decode("ascii")


def parse_header(data: bytes) -> dict:
    if len(data) < HEADER_SIZE:
        raise Reject(f"header needs {HEADER_SIZE} bytes, got {len(data)}")
    if data[0:4] != MAGIC:
        raise Reject(f"bad magic {data[0:4]!r}")
    version = u16(data, OFF["version"])
    if version != VERSION:
        raise Reject(f"unsupported version {version}")
    header_size = u16(data, OFF["header_size"])
    if header_size != HEADER_SIZE:
        raise Reject(f"bad header_size {header_size}")
    stored_crc = u32(data, OFF["header_crc32"])
    if stored_crc != header_crc32(data):
        raise Reject("header crc mismatch")

    flags = u32(data, OFF["flags"])
    if flags & ~FLAGS_V1:
        if flags & FLAG_SIGNED:
            raise Reject("signed package unsupported in v1")
        if flags & FLAG_COMPRESSED:
            raise Reject("compressed package unsupported in v1")
        raise Reject(f"unknown flags 0x{flags:08x}")
    if not flags & FLAG_AB_REQUIRED:
        raise Reject("A_B_REQUIRED flag missing")

    signature_offset = u32(data, OFF["signature_offset"])
    signature_length = u16(data, OFF["signature_length"])
    if signature_offset != 0 or signature_length != 0:
        raise Reject("signature block unsupported in v1")

    device = _read_ascii(data, "device")
    firmware = _read_ascii(data, "firmware")
    target_id = _read_ascii(data, "target_id")

    payload_offset = u32(data, OFF["payload_offset"])
    payload_length = u32(data, OFF["payload_length"])
    payload_sha = bytes(data[OFF["payload_sha256"]:OFF["payload_sha256"] + 32])
    table_offset = u32(data, OFF["file_table_offset"])
    table_count = u16(data, OFF["file_table_count"])
    entry_size = u16(data, OFF["file_entry_size"])
    total_size = u32(data, OFF["total_size"])
    reserved = u32(data, OFF["reserved"])

    if table_offset != HEADER_SIZE:
        raise Reject(f"file table must start at {HEADER_SIZE}")
    if entry_size != ENTRY_SIZE:
        raise Reject(f"bad file entry size {entry_size}")
    if table_count < 1 or table_count > MAX_FILES:
        raise Reject(f"bad file table count {table_count}")
    table_end = HEADER_SIZE + table_count * ENTRY_SIZE
    if payload_offset < table_end:
        raise Reject("payload overlaps file table")
    if payload_offset % 4:
        raise Reject("payload_offset not 4-byte aligned")
    if payload_length < 1:
        raise Reject("empty payload")
    if payload_offset + payload_length > total_size:
        raise Reject("payload extends past total_size")
    if total_size != payload_offset + payload_length:
        raise Reject("v1 total_size must equal payload end")
    if total_size > MAX_PACKAGE:
        raise Reject(f"package exceeds {MAX_PACKAGE} bytes")
    if not any(payload_sha):
        raise Reject("payload sha256 is all zero")
    if reserved != 0:
        raise Reject("reserved must be zero")

    slot = data[OFF["ab_slot"]]
    if slot not in (SLOT_A, SLOT_B, SLOT_AUTO):
        raise Reject(f"bad ab_slot {slot}")
    policy = data[OFF["slot_policy"]]
    if policy not in (0, 1):
        raise Reject(f"bad slot_policy {policy}")

    return {
        "version": version,
        "header_size": header_size,
        "flags": flags,
        "device": device,
        "firmware": firmware,
        "target_id": target_id,
        "payload_offset": payload_offset,
        "payload_length": payload_length,
        "payload_sha256": payload_sha,
        "slot": slot,
        "slot_policy": policy,
        "file_table_offset": table_offset,
        "file_table_count": table_count,
        "file_entry_size": entry_size,
        "total_size": total_size,
    }


def validate_target(header: dict, device: str, firmware: str, target_id: str) -> None:
    if header["device"] != device:
        raise Reject(f"device mismatch {header['device']!r} != {device!r}")
    if header["firmware"] != firmware:
        raise Reject(f"firmware mismatch {header['firmware']!r} != {firmware!r}")
    if header["target_id"] != target_id:
        raise Reject(f"target mismatch {header['target_id']!r} != {target_id!r}")


def _parse_path(buf: bytes, entry_off: int) -> str:
    raw = buf[entry_off + ENTRY_OFF["path"]:entry_off + ENTRY_OFF["path"] + 40]
    nul = raw.find(b"\x00")
    if nul < 0:
        raise Reject("file path not NUL terminated")
    value = raw[:nul]
    if not value:
        raise Reject("empty file path")
    if any(b < 0x20 or b > 0x7E for b in value):
        raise Reject("file path not printable ASCII")
    text = value.decode("ascii")
    if text.startswith("/") or "\\" in text or ".." in text.split("/"):
        raise Reject(f"unsafe file path {text!r}")
    return text


def parse_file_entries(data: bytes, header: dict) -> list[dict]:
    base = header["file_table_offset"]
    need = base + header["file_table_count"] * ENTRY_SIZE
    if len(data) < need:
        raise Reject("file table truncated")
    entries = []
    for index in range(header["file_table_count"]):
        off = base + index * ENTRY_SIZE
        path = _parse_path(data, off)
        file_offset = u32(data, off + ENTRY_OFF["file_offset"])
        file_length = u32(data, off + ENTRY_OFF["file_length"])
        sha = bytes(data[off + ENTRY_OFF["sha256"]:off + ENTRY_OFF["sha256"] + 32])
        if file_length < 1:
            raise Reject(f"{path}: empty file")
        if file_offset + file_length > header["payload_length"]:
            raise Reject(f"{path}: outside payload")
        if not any(sha):
            raise Reject(f"{path}: zero sha256")
        entries.append(
            {"path": path, "offset": file_offset, "length": file_length, "sha256": sha}
        )
    return entries


def validate_file_table(entries: list[dict], payload_length: int) -> None:
    if len(entries) != len(V1_FILES):
        raise Reject(f"v1 needs exactly {len(V1_FILES)} files")
    names = [entry["path"] for entry in entries]
    if names != list(V1_FILES):
        raise Reject(f"v1 allowlist/order must be {list(V1_FILES)}")
    seen: list[tuple[int, int]] = []
    for entry in entries:
        start = entry["offset"]
        end = start + entry["length"]
        if end > payload_length:
            raise Reject("file outside payload")
        for other_start, other_end in seen:
            if start < other_end and other_start < end:
                raise Reject("file entries overlap")
        seen.append((start, end))


def parse_package(data: bytes) -> dict:
    header = parse_header(data)
    if len(data) != header["total_size"]:
        raise Reject(f"package size {len(data)} != total_size {header['total_size']}")
    entries = parse_file_entries(data, header)
    validate_file_table(entries, header["payload_length"])
    payload = data[header["payload_offset"]:header["payload_offset"] + header["payload_length"]]
    if hashlib.sha256(payload).digest() != header["payload_sha256"]:
        raise Reject("payload sha256 mismatch")
    for entry in entries:
        chunk = payload[entry["offset"]:entry["offset"] + entry["length"]]
        if hashlib.sha256(chunk).digest() != entry["sha256"]:
            raise Reject(f"{entry['path']}: sha256 mismatch")
    return {"header": header, "entries": entries, "payload": payload}


def build_package(files: list[tuple[str, bytes]] | None = None) -> bytes:
    if files is None:
        files = [("chaos_link.ko", b"link-bytes"), ("sup.ko", b"sup-bytes")]
    payload = b""
    entries = []
    for path, body in files:
        entries.append((path, len(payload), body))
        payload += body
    payload = payload + b"\x00" * (align4(len(payload)) - len(payload))
    count = len(entries)
    payload_offset = align4(HEADER_SIZE + count * ENTRY_SIZE)
    total = payload_offset + len(payload)
    buf = build_header(
        payload_length=len(payload),
        payload_sha=hashlib.sha256(payload).digest(),
        count=count,
        payload_offset=payload_offset,
        total_size=total,
    )
    for index, (path, offset, body) in enumerate(entries):
        off = HEADER_SIZE + index * ENTRY_SIZE
        raw = path.encode("ascii")
        if len(raw) >= 40:
            raise ValueError("path too long")
        buf[off:off + 40] = raw + b"\x00" * (40 - len(raw))
        put_u32(buf, off + ENTRY_OFF["file_offset"], offset)
        put_u32(buf, off + ENTRY_OFF["file_length"], len(body))
        buf[off + ENTRY_OFF["sha256"]:off + ENTRY_OFF["sha256"] + 32] = hashlib.sha256(body).digest()
    buf[payload_offset:] = payload
    put_u32(buf, OFF["header_crc32"], 0)
    put_u32(buf, OFF["header_crc32"], header_crc32(bytes(buf)))
    return bytes(buf[:total])


def expect_reject(fn, *args, **kwargs) -> str:
    try:
        fn(*args, **kwargs)
    except Reject as exc:
        return str(exc)
    raise AssertionError("expected Reject, got success")


def _doc_layout(marker: str) -> list[tuple[int, int, str]]:
    text = DOC.read_text(encoding="utf-8")
    start = text.index(f"# BEGIN {marker}")
    end = text.index(f"# END {marker}", start)
    rows = []
    for line in text[start:end].splitlines():
        match = re.match(r"^(0x[0-9A-Fa-f]{2})\s+(\d+)\s+([a-z_0-9]+)$", line.strip())
        if match:
            rows.append((int(match.group(1), 16), int(match.group(2)), match.group(3)))
    if not rows:
        raise AssertionError(f"no layout rows in {marker}")
    return rows


def test_doc_header_layout() -> None:
    rows = _doc_layout("RECOVERY-PKG-LAYOUT")
    declared = [(off, size, name) for name, off, size, _kind in HEADER_FIELDS]
    assert rows == declared, f"doc header layout drift:\n doc={rows}\n code={declared}"
    cursor = 0
    for off, size, _name in rows:
        assert off == cursor, f"gap/overlap at 0x{off:02X}"
        cursor += size
    assert cursor == HEADER_SIZE, f"header ends at {cursor}, expected {HEADER_SIZE}"


def test_doc_file_layout() -> None:
    rows = _doc_layout("RECOVERY-FILE-ENTRY-LAYOUT")
    declared = [(off, size, name) for name, off, size, _kind in FILE_FIELDS]
    assert rows == declared, f"doc file layout drift:\n doc={rows}\n code={declared}"
    cursor = 0
    for off, size, _name in rows:
        assert off == cursor, f"gap/overlap at 0x{off:02X}"
        cursor += size
    assert cursor == ENTRY_SIZE, f"entry ends at {cursor}, expected {ENTRY_SIZE}"


def test_magic() -> None:
    header = parse_header(build_header())
    assert header["version"] == 1
    raw = build_header()
    assert raw[0:4] == b"CRP1"
    assert u32(raw, 0) == MAGIC_U32
    expect_reject(parse_header, b"CRP2" + bytes(raw[4:]))


def test_valid_header_and_fields() -> None:
    raw = build_header()
    header = parse_header(raw)
    assert header["device"] == "10p"
    assert header["firmware"] == "3.101.043"
    assert header["target_id"] == "10p-3.101.043"
    assert header["payload_offset"] == 288
    assert header["total_size"] == 288 + 1024
    assert header["slot"] == SLOT_AUTO
    validate_target(header, "10p", "3.101.043", "10p-3.101.043")
    expect_reject(validate_target, header, "10p", "3.101.050", "10p-3.101.043")
    expect_reject(validate_target, header, "9p", "3.101.043", "10p-3.101.043")
    expect_reject(validate_target, header, "10p", "3.101.043", "10p-3.101.036")


def test_length_boundaries() -> None:
    expect_reject(parse_header, b"")
    expect_reject(parse_header, bytes(HEADER_SIZE - 1))
    parse_header(bytes(build_header()[:HEADER_SIZE]))  # header alone is enough
    expect_reject(parse_header, bytes(HEADER_SIZE + 1))  # zero magic

    # exact 8 MiB total accepted; one byte over rejected, without allocating 8 MiB.
    payload_offset = 288
    exact = build_header(payload_length=MAX_PACKAGE - payload_offset, payload_offset=payload_offset)
    assert parse_header(exact)["total_size"] == MAX_PACKAGE
    over = build_header(payload_length=MAX_PACKAGE - payload_offset + 1, payload_offset=payload_offset)
    expect_reject(parse_header, over)

    zero = build_header(payload_length=0)
    expect_reject(parse_header, zero)
    unaligned = build_header(payload_offset=289)
    expect_reject(parse_header, unaligned)
    overlap = build_header(payload_offset=HEADER_SIZE + 2 * ENTRY_SIZE - 1)
    expect_reject(parse_header, overlap)
    mismatch = build_header(payload_length=10, total_size=288 + 11)
    expect_reject(parse_header, mismatch)


def test_header_integrity() -> None:
    raw = build_header()
    bad_crc = bytearray(raw)
    bad_crc[OFF["header_crc32"]] ^= 0xFF
    expect_reject(parse_header, bytes(bad_crc))

    bad_version = bytearray(raw)
    put_u16(bad_version, OFF["version"], 2)
    put_u32(bad_version, OFF["header_crc32"], header_crc32(bytes(bad_version)))
    expect_reject(parse_header, bytes(bad_version))

    bad_size = bytearray(raw)
    put_u16(bad_size, OFF["header_size"], 120)
    put_u32(bad_size, OFF["header_crc32"], header_crc32(bytes(bad_size)))
    expect_reject(parse_header, bytes(bad_size))

    reserved = bytearray(raw)
    put_u32(reserved, OFF["reserved"], 1)
    put_u32(reserved, OFF["header_crc32"], header_crc32(bytes(reserved)))
    expect_reject(parse_header, bytes(reserved))

    bad_slot = bytearray(raw)
    bad_slot[OFF["ab_slot"]] = 2
    put_u32(bad_slot, OFF["header_crc32"], header_crc32(bytes(bad_slot)))
    expect_reject(parse_header, bytes(bad_slot))

    bad_policy = bytearray(raw)
    bad_policy[OFF["slot_policy"]] = 2
    put_u32(bad_policy, OFF["header_crc32"], header_crc32(bytes(bad_policy)))
    expect_reject(parse_header, bytes(bad_policy))


def test_signature_and_flags_v1() -> None:
    signed = build_header(flags=FLAGS_V1 | FLAG_SIGNED, signature_length=64, signature_offset=2048)
    expect_reject(parse_header, signed)

    compressed = build_header(flags=FLAGS_V1 | FLAG_COMPRESSED)
    expect_reject(parse_header, compressed)

    no_ab = build_header(flags=0)
    expect_reject(parse_header, no_ab)

    unknown = build_header(flags=FLAGS_V1 | 0x80)
    expect_reject(parse_header, unknown)

    # Signature bytes present without the flag must also be rejected in v1.
    expect_reject(parse_header, build_header(signature_length=8))


def test_ascii_boundaries() -> None:
    raw = build_header(device="10p")
    assert parse_header(raw)["device"] == "10p"
    # No NUL inside the 8-byte device field.
    full = bytearray(raw)
    full[OFF["device"]:OFF["device"] + 8] = b"12345678"
    put_u32(full, OFF["header_crc32"], header_crc32(bytes(full)))
    expect_reject(parse_header, bytes(full))
    # Non-ASCII byte.
    non_ascii = bytearray(raw)
    non_ascii[OFF["device"]] = 0xFF
    put_u32(non_ascii, OFF["header_crc32"], header_crc32(bytes(non_ascii)))
    expect_reject(parse_header, bytes(non_ascii))
    # Long firmware does not fit 16 bytes.
    try:
        build_header(firmware="3.101.043-extra-long")
    except Reject:
        pass
    else:
        raise AssertionError("expected firmware overflow rejection")


def test_package_roundtrip() -> None:
    package = build_package()
    parsed = parse_package(package)
    assert [entry["path"] for entry in parsed["entries"]] == list(V1_FILES)
    assert parsed["header"]["device"] == "10p"
    assert len(package) == parsed["header"]["total_size"]


def test_package_payload_hash() -> None:
    package = bytearray(build_package())
    payload_offset = u32(package, OFF["payload_offset"])
    package[payload_offset] ^= 0x01
    expect_reject(parse_package, bytes(package))


def test_package_truncated() -> None:
    package = build_package()
    expect_reject(parse_package, package[:-1])


def test_file_table_bounds() -> None:
    package = bytearray(build_package())
    base = HEADER_SIZE
    # count 0 / 17
    for count in (0, 17):
        bad = bytearray(package)
        put_u16(bad, OFF["file_table_count"], count)
        put_u32(bad, OFF["header_crc32"], header_crc32(bytes(bad)))
        expect_reject(parse_package, bytes(bad))

    # bad entry size
    bad = bytearray(package)
    put_u16(bad, OFF["file_entry_size"], 64)
    put_u32(bad, OFF["header_crc32"], header_crc32(bytes(bad)))
    expect_reject(parse_package, bytes(bad))

    # truncated file table
    expect_reject(parse_package, package[:HEADER_SIZE + ENTRY_SIZE])


def test_file_table_semantics() -> None:
    package = bytearray(build_package())
    base = HEADER_SIZE
    payload_len = u32(package, OFF["payload_length"])
    payload_offset = u32(package, OFF["payload_offset"])

    # Path traversal / absolute path.
    for unsafe in ("../sup.ko", "/sup.ko", "a/../../sup.ko"):
        bad = bytearray(package)
        raw = unsafe.encode("ascii")
        bad[base:base + 40] = raw + b"\x00" * (40 - len(raw))
        put_u32(bad, OFF["header_crc32"], header_crc32(bytes(bad)))
        expect_reject(parse_package, bytes(bad))

    # Not NUL-terminated.
    bad = bytearray(package)
    bad[base:base + 40] = b"A" * 40
    put_u32(bad, OFF["header_crc32"], header_crc32(bytes(bad)))
    expect_reject(parse_package, bytes(bad))

    # Out-of-range file.
    bad = bytearray(package)
    put_u32(bad, base + ENTRY_OFF["file_length"], payload_len + 1)
    put_u32(bad, OFF["header_crc32"], header_crc32(bytes(bad)))
    expect_reject(parse_package, bytes(bad))

    # Zero hash.
    bad = bytearray(package)
    bad[base + ENTRY_OFF["sha256"]:base + ENTRY_OFF["sha256"] + 32] = bytes(32)
    put_u32(bad, OFF["header_crc32"], header_crc32(bytes(bad)))
    expect_reject(parse_package, bytes(bad))

    # Overlapping entries.
    bad = bytearray(package)
    put_u32(bad, base + ENTRY_OFF["file_offset"], 0)
    put_u32(bad, HEADER_SIZE + ENTRY_SIZE + ENTRY_OFF["file_offset"], 0)
    put_u32(bad, OFF["header_crc32"], header_crc32(bytes(bad)))
    expect_reject(parse_package, bytes(bad))

    # Wrong allowlist member and order.
    bad = bytearray(package)
    raw = b"other.ko"
    bad[base:base + 40] = raw + b"\x00" * (40 - len(raw))
    put_u32(bad, OFF["header_crc32"], header_crc32(bytes(bad)))
    expect_reject(parse_package, bytes(bad))


def test_package_extends_past_total() -> None:
    package = bytearray(build_package())
    payload_offset = u32(package, OFF["payload_offset"])
    put_u32(package, OFF["payload_length"], u32(package, OFF["payload_length"]) + 1)
    put_u32(package, OFF["total_size"], u32(package, OFF["total_size"]) + 1)
    put_u32(package, OFF["header_crc32"], header_crc32(bytes(package)))
    expect_reject(parse_package, bytes(package))


def test_file_table_validation_direct() -> None:
    entries = [
        {"path": "chaos_link.ko", "offset": 0, "length": 4, "sha256": b"x" * 32},
        {"path": "sup.ko", "offset": 4, "length": 4, "sha256": b"y" * 32},
    ]
    validate_file_table(entries, 8)
    expect_reject(validate_file_table, entries[:1], 8)
    expect_reject(validate_file_table, [entries[0], entries[0]], 8)
    expect_reject(validate_file_table, entries, 7)


def main() -> int:
    tests = [
        test_doc_header_layout,
        test_doc_file_layout,
        test_magic,
        test_valid_header_and_fields,
        test_length_boundaries,
        test_header_integrity,
        test_signature_and_flags_v1,
        test_ascii_boundaries,
        test_package_roundtrip,
        test_package_payload_hash,
        test_package_truncated,
        test_file_table_bounds,
        test_file_table_semantics,
        test_package_extends_past_total,
        test_file_table_validation_direct,
    ]
    failures = 0
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - host test runner
            failures += 1
            print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}")
        else:
            print(f"PASS {test.__name__}")
    if failures:
        print(f"FAILED: {failures}/{len(tests)}")
        return 1
    print(f"PASS: recovery package header v1 ({len(tests)} cases, magic=CRP1, header=128B, entry=80B)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
