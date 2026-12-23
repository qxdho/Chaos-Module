#!/usr/bin/env python3
"""Normalize relocation types in an ET_REL ARM module before verification.

The 043 loader accepts a fixed relocation set. clang can emit
R_ARM_TARGET1 (38) for some relocations; the existing plugin/fetch builds
rewrite it to R_ARM_ABS32 (2), which has the same static-link meaning.
Keep this in one place so every independent module uses the same rule.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

ARM_ABS32 = 2
ARM_TARGET1 = 38
SUPPORTED = {ARM_ABS32, 10, 30, 47, 48}


def normalize(path: Path) -> int:
    data = bytearray(path.read_bytes())
    if data[:4] != b"\x7fELF" or data[4:7] != b"\x01\x01\x01":
        raise SystemExit(f"not ELF32 little-endian: {path}")
    shoff, = struct.unpack_from("<I", data, 0x20)
    shentsize, shnum = struct.unpack_from("<HH", data, 0x2E)
    replaced = 0
    for i in range(shnum):
        section = struct.unpack_from("<10I", data, shoff + i * shentsize)
        if section[1] != 9:  # SHT_REL
            continue
        for offset in range(section[4], section[4] + section[5], 8):
            info, = struct.unpack_from("<I", data, offset + 4)
            kind = info & 0xFF
            if kind == ARM_TARGET1:
                struct.pack_into("<I", data, offset + 4, (info & ~0xFF) | ARM_ABS32)
                replaced += 1
            elif kind not in SUPPORTED:
                raise SystemExit(f"unsupported ARM relocation type {kind} in {path}")
    if replaced:
        path.write_bytes(data)
    return replaced


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: normalize_ko_relocs.py <module.ko>", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    n = normalize(path)
    print(f"relocations normalized: TARGET1->ABS32 {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
