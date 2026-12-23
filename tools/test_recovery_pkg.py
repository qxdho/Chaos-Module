#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Host tests for supervisor/link/recovery_pkg.c (real C, host clang).

Builds a tiny C harness together with recovery_pkg.c, feeds it CRP1 v1
packages, and checks the parser's status codes.  No firmware, no malloc,
no production build files are touched.

Run from projects/Chaos-Module:
    python tools/test_recovery_pkg.py

CLANG=... can point at a specific clang.  If clang is unavailable the test
prints SKIP and returns 2 instead of silently passing.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINK_DIR = ROOT / "supervisor" / "link"
TOOLS_DIR = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent.parent

sys.path.insert(0, str(TOOLS_DIR))
import test_recovery_header as rh  # noqa: E402  (layout/builder single source)

OK = 0
BAD = 0x01
TOO_LARGE = 0x0D
BAD_MAGIC = 0x20
BAD_VERSION = 0x21
BAD_HEADER = 0x22
TARGET_MISMATCH = 0x23
HASH_MISMATCH = 0x24
SIGNATURE = 0x25
RANGE = 0x27
SLOT = 0x28
FILE_TABLE = 0x2C

HARNESS_C = r"""
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

#include "recovery_pkg.h"

static uint8_t g_buf[RECOVERY_PKG_MAX_SIZE + 4096u];

int main(int argc, char **argv)
{
    FILE *f;
    size_t n;
    struct recovery_pkg_target expect;
    struct recovery_pkg pkg;
    int rc;
    uint32_t i;

    if (argc != 5) {
        fprintf(stderr, "usage: %s package device firmware target\n", argv[0]);
        return 2;
    }
    f = fopen(argv[1], "rb");
    if (f == NULL) {
        perror("fopen");
        return 2;
    }
    n = fread(g_buf, 1u, sizeof(g_buf), f);
    fclose(f);

    expect.device = argv[2];
    expect.firmware = argv[3];
    expect.target_id = argv[4];
    rc = recovery_pkg_parse(g_buf, (uint32_t)n, &expect, &pkg);

    printf("rc=%d\n", rc);
    printf("len=%u\n", (unsigned)n);
    if (rc == RECOVERY_PKG_OK) {
        printf("flags=%u\n", (unsigned)pkg.flags);
        printf("payload_offset=%u\n", (unsigned)pkg.payload_offset);
        printf("payload_length=%u\n", (unsigned)pkg.payload_length);
        printf("file_count=%u\n", (unsigned)pkg.file_count);
        printf("ab_slot=%u\n", (unsigned)pkg.ab_slot);
        printf("slot_policy=%u\n", (unsigned)pkg.slot_policy);
        for (i = 0u; i < pkg.file_count; ++i) {
            printf("file%u=%s:%u:%u\n", (unsigned)i, pkg.files[i].path,
                   (unsigned)pkg.files[i].offset,
                   (unsigned)pkg.files[i].length);
        }
    }
    return 0;
}
"""

_TMP: Path | None = None
_EXE: Path | None = None


def find_clang() -> str | None:
    override = os.environ.get("CLANG")
    if override:
        return override
    found = shutil.which("clang") or shutil.which("clang.exe")
    if found:
        return found
    llvm_root = WORKSPACE / ".tools" / "llvm"
    if llvm_root.is_dir():
        for candidate in sorted(llvm_root.glob("*/bin/clang.exe")):
            if candidate.is_file():
                return str(candidate)
        for candidate in sorted(llvm_root.glob("*/bin/clang")):
            if candidate.is_file():
                return str(candidate)
    return None


def run_logged(cmd: list[str], log_path: Path, cwd: Path) -> int:
    """Run a child with stdout/stderr redirected to a file.

    Pipes are deliberately avoided: in some DSH sandboxes child processes
    cannot create named pipes, while plain file redirection works.
    """
    with open(log_path, "wb") as log:
        proc = subprocess.run(cmd, cwd=str(cwd), stdout=log, stderr=subprocess.STDOUT)
    return proc.returncode


def build_harness(clang: str, tmp: Path) -> Path:
    harness_c = tmp / "recovery_harness.c"
    harness_c.write_text(HARNESS_C, encoding="ascii")
    exe = tmp / ("recovery_harness.exe" if os.name == "nt" else "recovery_harness")
    log = tmp / "build.log"
    cmd = [
        clang,
        "-std=c11",
        "-O1",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-I" + str(LINK_DIR),
        str(LINK_DIR / "recovery_pkg.c"),
        str(harness_c),
        "-o",
        str(exe),
    ]
    rc = run_logged(cmd, log, tmp)
    if rc != 0:
        text = log.read_text(encoding="utf-8", errors="replace")
        raise RuntimeError(f"clang failed (rc={rc}):\n{text}")
    return exe


def run_case(tag: str, data: bytes, *, device: str = "10p",
             firmware: str = "3.101.043", target: str = "10p-3.101.043") -> dict:
    assert _TMP is not None and _EXE is not None
    pkg_path = _TMP / f"{tag}.bin"
    out_path = _TMP / f"{tag}.out"
    pkg_path.write_bytes(data)
    rc = run_logged([str(_EXE), str(pkg_path), device, firmware, target], out_path, _TMP)
    text = out_path.read_text(encoding="utf-8", errors="replace")
    if rc != 0:
        raise AssertionError(f"{tag}: harness failed rc={rc}\n{text}")
    result: dict[str, object] = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    if "rc" not in result:
        raise AssertionError(f"{tag}: harness produced no rc\n{text}")
    result["rc"] = int(str(result["rc"]))
    return result


def expect_rc(tag: str, data: bytes, want: int, **kwargs) -> dict:
    result = run_case(tag, data, **kwargs)
    got = result["rc"]
    assert got == want, f"{tag}: rc={got} (0x{got:x}), want {want} (0x{want:x})"
    return result


def refresh_crc(pkg: bytearray) -> None:
    rh.put_u32(pkg, rh.OFF["header_crc32"], 0)
    rh.put_u32(pkg, rh.OFF["header_crc32"], rh.header_crc32(bytes(pkg)))


def valid_package() -> bytearray:
    return bytearray(rh.build_package())


def test_valid_package() -> None:
    pkg = valid_package()
    result = expect_rc("valid", bytes(pkg), OK)
    assert result["file_count"] == "2", result
    payload_offset = rh.u32(pkg, rh.OFF["payload_offset"])
    payload_length = rh.u32(pkg, rh.OFF["payload_length"])
    assert result["payload_offset"] == str(payload_offset)
    assert result["payload_length"] == str(payload_length)
    assert result["ab_slot"] == "255"
    assert result["slot_policy"] == "1"
    assert result["file0"] == "chaos_link.ko:0:10", result
    assert result["file1"] == "sup.ko:10:9", result


def test_unsigned_v1_accepted() -> None:
    pkg = valid_package()
    assert rh.u32(pkg, rh.OFF["flags"]) == rh.FLAGS_V1  # AB_REQUIRED only
    result = expect_rc("unsigned_v1", bytes(pkg), OK)
    assert result["flags"] == str(rh.FLAGS_V1), result


def test_bad_magic() -> None:
    pkg = valid_package()
    pkg[0:4] = b"CRP2"
    expect_rc("bad_magic", bytes(pkg), BAD_MAGIC)


def test_truncated_and_short_header() -> None:
    pkg = valid_package()
    expect_rc("truncated", bytes(pkg[:-1]), RANGE)
    expect_rc("short_header", bytes(pkg[: rh.HEADER_SIZE - 1]), BAD_HEADER)


def test_header_integrity() -> None:
    pkg = valid_package()
    bad = bytearray(pkg)
    bad[rh.OFF["header_crc32"]] ^= 0xFF
    expect_rc("bad_crc", bytes(bad), BAD_HEADER)

    bad = bytearray(pkg)
    rh.put_u16(bad, rh.OFF["version"], 2)
    refresh_crc(bad)
    expect_rc("bad_version", bytes(bad), BAD_VERSION)


def test_file_table_oob() -> None:
    pkg = valid_package()
    payload_length = rh.u32(pkg, rh.OFF["payload_length"])
    base = rh.HEADER_SIZE
    rh.put_u32(pkg, base + rh.ENTRY_OFF["file_length"], payload_length + 1)
    refresh_crc(pkg)
    expect_rc("file_table_oob", bytes(pkg), RANGE)


def test_payload_hash_mismatch() -> None:
    pkg = valid_package()
    payload_offset = rh.u32(pkg, rh.OFF["payload_offset"])
    pkg[payload_offset] ^= 0x01
    expect_rc("payload_hash_mismatch", bytes(pkg), HASH_MISMATCH)


def test_file_hash_mismatch() -> None:
    pkg = valid_package()
    payload_offset = rh.u32(pkg, rh.OFF["payload_offset"])
    payload_length = rh.u32(pkg, rh.OFF["payload_length"])
    pkg[payload_offset] ^= 0x01
    # Keep the package-level hash valid so the per-file hash check is reached.
    payload = bytes(pkg[payload_offset:payload_offset + payload_length])
    pkg[rh.OFF["payload_sha256"]:rh.OFF["payload_sha256"] + 32] = hashlib.sha256(payload).digest()
    refresh_crc(pkg)
    expect_rc("file_hash_mismatch", bytes(pkg), HASH_MISMATCH)


def test_signature_rejected() -> None:
    pkg = valid_package()
    payload_offset = rh.u32(pkg, rh.OFF["payload_offset"])
    rh.put_u32(pkg, rh.OFF["flags"], rh.FLAGS_V1 | rh.FLAG_SIGNED)
    rh.put_u32(pkg, rh.OFF["signature_offset"], payload_offset)
    rh.put_u16(pkg, rh.OFF["signature_length"], 64)
    refresh_crc(pkg)
    expect_rc("signed_flag", bytes(pkg), SIGNATURE)

    pkg = valid_package()
    rh.put_u16(pkg, rh.OFF["signature_length"], 8)
    refresh_crc(pkg)
    expect_rc("signature_length_only", bytes(pkg), SIGNATURE)


def test_target_mismatch() -> None:
    pkg = valid_package()
    expect_rc("target_firmware", bytes(pkg), TARGET_MISMATCH, firmware="3.101.050")
    expect_rc("target_device", bytes(pkg), TARGET_MISMATCH, device="9p")


def test_file_table_semantics() -> None:
    pkg = valid_package()
    rh.put_u16(pkg, rh.OFF["file_table_count"], 0)
    refresh_crc(pkg)
    expect_rc("count_zero", bytes(pkg), FILE_TABLE)

    pkg = valid_package()
    base = rh.HEADER_SIZE
    raw = b"../sup.ko"
    pkg[base:base + 40] = raw + b"\x00" * (40 - len(raw))
    refresh_crc(pkg)
    expect_rc("unsafe_path", bytes(pkg), FILE_TABLE)

    pkg = valid_package()
    rh.put_u32(pkg, rh.OFF["payload_offset"], rh.u32(pkg, rh.OFF["payload_offset"]) + 1)
    refresh_crc(pkg)
    expect_rc("unaligned_payload", bytes(pkg), RANGE)


def main() -> int:
    global _TMP, _EXE

    clang = find_clang()
    if not clang:
        print("SKIP: host clang not found (set CLANG=...); C parser was not compiled")
        return 2

    print(f"clang: {clang}")
    tests = [
        test_valid_package,
        test_unsigned_v1_accepted,
        test_bad_magic,
        test_truncated_and_short_header,
        test_header_integrity,
        test_file_table_oob,
        test_payload_hash_mismatch,
        test_file_hash_mismatch,
        test_signature_rejected,
        test_target_mismatch,
        test_file_table_semantics,
    ]

    # Note: tempfile.mkdtemp() creates mode 0700 directories; the DSH Windows
    # sandbox denies writes inside those. os.mkdir() keeps inherited ACLs and
    # works, so the temp dir lives under tools/ and is removed afterwards.
    tmp_path = TOOLS_DIR / f".recovery_pkg_tmp_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    os.mkdir(tmp_path)
    _TMP = tmp_path
    tests = [
        test_valid_package,
        test_unsigned_v1_accepted,
        test_bad_magic,
        test_truncated_and_short_header,
        test_header_integrity,
        test_file_table_oob,
        test_payload_hash_mismatch,
        test_file_hash_mismatch,
        test_signature_rejected,
        test_target_mismatch,
        test_file_table_semantics,
    ]

    failures = 0
    try:
        try:
            _EXE = build_harness(clang, _TMP)
        except RuntimeError as exc:
            print(f"FAIL build: {exc}")
            return 1

        for test in tests:
            try:
                test()
            except Exception as exc:  # noqa: BLE001 - host test runner
                failures += 1
                print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}")
            else:
                print(f"PASS {test.__name__}")
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)

    if failures:
        print(f"FAILED: {failures}/{len(tests)}")
        return 1
    print(f"PASS: recovery_pkg v1 ({len(tests)} cases, CRP1 header=128B, entry=80B, host clang)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
