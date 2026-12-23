#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 chaos_link 192 字节状态块布局（host 测试，不依赖固件）。

做两件事：
  1. 从 supervisor/link/link_status.h 解析 LINK_STATUS_SIZE / 版本 / OFFSET 宏；
  2. 用宿主机 C 编译器编译一个探针（包含真实 link_status.h + link_status.c），
     由编译器 _Static_assert 和运行期 offsetof 双重确认布局，并检查初始化值。

没有 C 编译器时退化为只校验头文件宏（会打印跳过提示），但仍然会失败于
宏之间的不一致。不会调用固件、不会加载 .ko。

用法:
    python tools/test_link_status.py
    python tools/test_link_status.py --cc clang
"""
import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK_DIR = ROOT / "supervisor" / "link"
HEADER = LINK_DIR / "link_status.h"
STATUS_C = LINK_DIR / "link_status.c"

# 对外契约：一旦改动就必须同时改这里和 link_status.h。
EXPECTED_OFFSETS = {
    "magic": 0x00,
    "version": 0x04,
    "state": 0x08,
    "protocol": 0x0C,
    "bt_state": 0x10,
    "last_error": 0x14,
    "slot": 0x18,
    "recovery": 0x1C,
    "uptime_ms": 0x20,
    "caps": 0x24,
    "pending_slot": 0x28,
    "received_bytes": 0x2C,
    "expected_bytes": 0x30,
    "last_cmd": 0x34,
    "reg_rc": 0x38,
    "flags": 0x3C,
    "reserved": 0x40,
}
EXPECTED_SIZE = 192
EXPECTED_LAYOUT_VERSION = 1
EXPECTED_PROTOCOL_VERSION = 1
EXPECTED_MAGIC = 0x4B4E4C43  # "CLNK"


def fail(message):
    print(f"FAIL: {message}")
    return 1


def parse_header():
    text = HEADER.read_text(encoding="utf-8")
    macros = {}
    # 头文件里既有 LINK_STATUS_SIZE/LAYOUT_VERSION/MAGIC，也有
    # LINK_PROTOCOL_VERSION（协议版本与布局版本独立）。
    for name, value in re.findall(
        r"^#define\s+LINK_(?:STATUS_)?(MAGIC|LAYOUT_VERSION|PROTOCOL_VERSION|SIZE)\s+"
        r"UINT32_C\(([^)]+)\)",
        text,
        re.MULTILINE,
    ):
        macros[name] = int(value, 0)
    offsets = {}
    for name, value in re.findall(
        r"^#define\s+LINK_STATUS_OFF_([A-Z_]+)\s+UINT32_C\(([^)]+)\)",
        text,
        re.MULTILINE,
    ):
        offsets[name.lower()] = int(value, 0)
    return macros, offsets, text


def find_cc(explicit):
    if explicit:
        if Path(explicit).exists() or shutil.which(explicit):
            return explicit
        raise SystemExit(f"指定的 C 编译器不存在: {explicit}")
    for name in ("clang", "cc", "gcc", "clang-19", "clang-18"):
        found = shutil.which(name)
        if found:
            return found
    workspace = ROOT.parents[1]
    patterns = [
        workspace / ".tools" / "llvm" / "*" / "bin" / "clang.exe",
        workspace / ".tools" / "llvm" / "*" / "bin" / "clang",
    ]
    for pattern in patterns:
        matches = sorted(glob.glob(str(pattern)))
        if matches:
            return matches[0]
    return None


def probe_source():
    checks = "\n".join(
        f'_Static_assert(offsetof(struct link_status, {field}) == {value:#04x}u, '
        f'"{field} offset");'
        for field, value in EXPECTED_OFFSETS.items()
    )
    prints = "\n".join(
        f'    printf("off_{field}=%u\\n", (unsigned)offsetof(struct link_status, {field}));'
        for field in EXPECTED_OFFSETS
    )
    return f"""\
#include <stdio.h>
#include <stddef.h>
#include "link_status.h"

_Static_assert(sizeof(struct link_status) == LINK_STATUS_SIZE, "size");
{checks}

int main(void)
{{
    struct link_status s;
    printf("sizeof=%u\\n", (unsigned)sizeof(struct link_status));
{prints}
    printf("magic=0x%08X\\n", (unsigned)LINK_STATUS_MAGIC);
    printf("version=%u\\n", (unsigned)LINK_STATUS_LAYOUT_VERSION);
    printf("protocol=%u\\n", (unsigned)LINK_PROTOCOL_VERSION);

    link_status_init(&s, LINK_SLOT_UNKNOWN, LINK_BT_UNSUPPORTED,
                     LINK_PROTOCOL_VERSION);
    printf("init_magic=0x%08X\\n", (unsigned)s.magic);
    printf("init_version=%u\\n", (unsigned)s.version);
    printf("init_protocol=%u\\n", (unsigned)s.protocol);
    printf("init_state=%u\\n", (unsigned)s.state);
    printf("init_bt_state=%u\\n", (unsigned)s.bt_state);
    printf("init_slot=0x%08X\\n", (unsigned)s.slot);
    printf("init_recovery=%u\\n", (unsigned)s.recovery);
    printf("init_caps=%u\\n", (unsigned)s.caps);
    printf("init_valid=%d\\n", link_status_is_valid(&s));

    link_status_set_state(&s, LINK_STATE_READY, 0);
    printf("ready_state=%u\\n", (unsigned)s.state);
    printf("ready_error=%d\\n", (int)s.last_error);
    link_status_set_state(&s, LINK_STATE_FAULT, -12);
    printf("fault_state=%u\\n", (unsigned)s.state);
    printf("fault_error=%d\\n", (int)s.last_error);
    link_status_set_bt_state(&s, LINK_BT_FAULT, -5);
    printf("bt_fault_state=%u\\n", (unsigned)s.bt_state);
    printf("bt_fault_error=%d\\n", (int)s.last_error);
    link_status_set_uptime(&s, 1234u);
    printf("uptime=%u\\n", (unsigned)s.uptime_ms);
    printf("bad_valid=%d\\n", link_status_is_valid(NULL));
    return 0;
}}
"""


def run_compiled_test(cc):
    # 不用系统 temp：本仓库的 Windows 沙箱只保证工作区可写。
    # 直接写在已存在的源码目录（不新建子目录——部分工作区里新目录会继承
    # 异常权限）；可用 CHAOS_LINK_TEST_SCRATCH 指定其他已存在目录。
    scratch_root = Path(os.environ.get("CHAOS_LINK_TEST_SCRATCH", str(LINK_DIR)))
    if not scratch_root.is_dir():
        raise SystemExit(f"FAIL: scratch directory does not exist: {scratch_root}")
    stamp = f"{os.getpid()}_{int(time.time() * 1000)}"
    probe = scratch_root / f"probe_{stamp}.c"
    exe = scratch_root / (f"probe_{stamp}.exe" if os.name == "nt" else f"probe_{stamp}")
    try:
        probe.write_text(probe_source(), encoding="utf-8")
        cmd = [
            cc,
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(LINK_DIR),
            str(probe),
            str(STATUS_C),
            "-o",
            str(exe),
        ]
        built = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
        if built.returncode != 0:
            print("  cc:", " ".join(cmd))
            print(built.stdout[-4000:])
            print(built.stderr[-4000:])
            raise SystemExit(f"FAIL: host probe compile failed (cc={cc})")
        run = subprocess.run([str(exe)], capture_output=True, text=True, errors="replace")
        if run.returncode != 0:
            print(run.stderr[-4000:])
            raise SystemExit("FAIL: host probe exited non-zero")
        values = {}
        for line in run.stdout.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
        return values
    finally:
        for path in (probe, exe):
            try:
                path.unlink()
            except OSError:
                pass


def check_values(values):
    for field, want in EXPECTED_OFFSETS.items():
        got = int(values[f"off_{field}"], 0)
        if got != want:
            return fail(f"offsetof({field}) = {got:#x}, expected {want:#x}")
    expected = {
        "sizeof": EXPECTED_SIZE,
        "magic": EXPECTED_MAGIC,
        "version": EXPECTED_LAYOUT_VERSION,
        "protocol": EXPECTED_PROTOCOL_VERSION,
        "init_magic": EXPECTED_MAGIC,
        "init_version": EXPECTED_LAYOUT_VERSION,
        "init_protocol": EXPECTED_PROTOCOL_VERSION,
        "init_state": 0,  # LINK_STATE_OFFLINE
        "init_bt_state": 4,  # LINK_BT_UNSUPPORTED
        "init_slot": 0xFFFFFFFF,
        "init_recovery": 0,
        "init_caps": 1,  # LINK_CAP_STATUS
        "init_valid": 1,
        "ready_state": 2,
        "ready_error": 0,
        "fault_state": 3,
        "fault_error": -12,
        "bt_fault_state": 3,
        "bt_fault_error": -5,
        "uptime": 1234,
        "bad_valid": 0,
    }
    for key, want in expected.items():
        if key not in values:
            return fail(f"probe output missing {key}")
        got = int(values[key], 0)
        if got != want:
            return fail(f"{key} = {got}, expected {want}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cc", help="宿主机 C 编译器（默认 clang/cc/gcc 或工作区工具链）")
    args = ap.parse_args()

    for path in (HEADER, STATUS_C):
        if not path.exists():
            print(f"FAIL: missing {path}")
            return 1

    macros, offsets, text = parse_header()
    errors = 0
    if macros.get("SIZE") != EXPECTED_SIZE:
        errors += fail(f"LINK_STATUS_SIZE = {macros.get('SIZE')}, expected {EXPECTED_SIZE}")
    if macros.get("LAYOUT_VERSION") != EXPECTED_LAYOUT_VERSION:
        errors += fail("LINK_STATUS_LAYOUT_VERSION mismatch")
    if macros.get("PROTOCOL_VERSION") != EXPECTED_PROTOCOL_VERSION:
        errors += fail("LINK_PROTOCOL_VERSION mismatch")
    if macros.get("MAGIC") != EXPECTED_MAGIC:
        errors += fail("LINK_STATUS_MAGIC mismatch")
    for field, want in EXPECTED_OFFSETS.items():
        if field not in offsets:
            errors += fail(f"missing LINK_STATUS_OFF_{field.upper()} define")
        elif offsets[field] != want:
            errors += fail(
                f"LINK_STATUS_OFF_{field.upper()} = {offsets[field]:#x}, expected {want:#x}"
            )
    if "_Static_assert(sizeof(struct link_status) == LINK_STATUS_SIZE" not in text:
        errors += fail("header lacks sizeof _Static_assert")

    print(f"header: size={macros.get('SIZE')} fields={len(offsets)}")

    cc = find_cc(args.cc)
    if cc is None:
        print("SKIP: 找不到 C 编译器，未做编译期布局校验（宏检查已通过）")
    else:
        print(f"probe: cc={cc}")
        values = run_compiled_test(cc)
        errors += check_values(values)
        if not errors:
            print("compiled layout: size=192, all field offsets match")

    if errors:
        print("FAILED")
        return 1
    print("PASS: link status ABI 192B layout OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
