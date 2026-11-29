#!/usr/bin/env python3
"""Verify exact firmware bytes and execute selected native leaf interfaces.

This tool uses machine execution fixtures; it imports no legacy Chaos probes or
business logic. Startup copy records are firmware layout facts, not host code.
"""
from pathlib import Path
import argparse
import hashlib
import json
import struct
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC

EXPECTED_SHA = '519307675665e4866d722a8119a98589c397b614ac3294cb87bfc86de45756ec'
EXPECTED_BYTES = 13795728
CODE = 0x0C0C0000
RETURN = 0x0F000000
OBJECT = 0x20040000
GET_WIDTH = 0x0C13CD55
GET_HEIGHT = 0x0C13CD75


def machine(ap):
    emulator = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    length = (len(ap) + 4095) & ~4095
    for address in (CODE, 0x2C0C0000):
        emulator.mem_map(address, length)
        emulator.mem_write(address, ap)
    emulator.mem_map(0x20000000, 0x800000)
    for address in (0x00200000, 0x1C000000, 0x3C000000):
        emulator.mem_map(address, 0x200000)
    # The exact AP's startup records describe SRAM and PSRAM copy ranges.
    # Populate both data and instruction aliases; do not substitute return values.
    copies = (
        (0xAA8, (0x2C0FC6CC, 0x200B2860, 0x2C10D438), 0x1FE00000),
        (0xB20, (0x2C10D440, 0x3C000000, 0x2C18D940), 0x20000000),
    )
    for table, expected, alias_delta in copies:
        observed = struct.unpack_from('<III', ap, table)
        if observed != expected:
            raise ValueError('Unexpected startup copy record')
        first, destination, last = observed
        body = ap[first - 0x2C0C0000:last - 0x2C0C0000]
        emulator.mem_write(destination, body)
        emulator.mem_write(destination - alias_delta, body)
    emulator.mem_map(RETURN, 4096)
    return emulator


def call(emulator, address, argument):
    emulator.reg_write(UC_ARM_REG_R0, argument)
    emulator.reg_write(UC_ARM_REG_SP, 0x207FF000)
    emulator.reg_write(UC_ARM_REG_LR, RETURN | 1)
    emulator.emu_start(address, RETURN, count=2000)
    if emulator.reg_read(UC_ARM_REG_PC) != RETURN:
        raise ValueError('Native call did not return within the instruction bound')
    return emulator.reg_read(UC_ARM_REG_R0)


def verify(ap):
    digest = hashlib.sha256(ap).hexdigest()
    if len(ap) != EXPECTED_BYTES or digest != EXPECTED_SHA:
        raise ValueError('Wrong firmware: refusing to execute any interfaces')
    emulator = machine(ap)
    checks = 0
    for width, height in ((1, 1), (336, 480), (480, 336), (1024, 2048)):
        emulator.mem_write(OBJECT, struct.pack('<ii', width, height))
        if call(emulator, GET_WIDTH, OBJECT) != width:
            raise ValueError('Horizontal resolution interface mismatch')
        if call(emulator, GET_HEIGHT, OBJECT) != height:
            raise ValueError('Vertical resolution interface mismatch')
        checks += 2
    proxies = []
    for label, address in (('event_code', 0x0C588211), ('event_user_data', 0x0C588311)):
        offset = (address & ~1) - CODE
        raw = ap[offset:offset + 8]
        # Thumb LDR.W pc,[pc,#0] + literal destination.
        target = struct.unpack_from('<I', raw, 4)[0] if raw[:4] == b'\x5f\xf8\x00\xf0' else None
        proxies.append({'interface': label, 'address': hex(address),
                        'literal_target': hex(target) if target is not None else None,
                        'status': 'boot-copied code executed, not a ROM stub'})
    event_checks = []
    for code in (0, 25, 52, 0x7FFF):
        emulator.mem_write(OBJECT, struct.pack('<4I', 0, 0, code, 0x20061000))
        actual_code = call(emulator, 0x0C588211, OBJECT)
        actual_data = call(emulator, 0x0C588311, OBJECT)
        if actual_code != code or actual_data != 0x20061000:
            raise ValueError('Native event accessor mismatch')
        event_checks.append({'input_code': code, 'code': actual_code, 'user_data': hex(actual_data)})
        checks += 2
    return {
        'target': '10p-3.101.043', 'ap_bytes': len(ap), 'ap_sha256': digest,
        'native_leaf_checks': checks,
        'verified_interfaces': [
            {'address': hex(GET_WIDTH), 'kind': 'horizontal resolution accessor', 'observed_field_offset': 0},
            {'address': hex(GET_HEIGHT), 'kind': 'vertical resolution accessor', 'observed_field_offset': 4},
        ],
        'boot_copied_proxies': proxies,
        'event_checks': event_checks,
        'limits': 'Does not validate app registration, UI lifecycle, GPU, Bluetooth, filesystem or actual device behaviour.',
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('ap', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = verify(args.ap.read_bytes())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(f'Exact firmware verified; {report["native_leaf_checks"]} native accessor checks passed.')
    print('Display and event accessors verified; no full UI or hardware success is claimed.')


if __name__ == '__main__':
    main()
