#!/usr/bin/env python3
"""Execute the new Rust ARM ELF against the exact native firmware interfaces.

This is a developer probe, not a full-device emulator or installer. The Python
image oracle follows the mathematical definition and imports no old algorithms.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path
from elftools.elf.elffile import ELFFile
from unicorn.arm_const import (
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP,
    UC_ARM_REG_LR, UC_ARM_REG_PC,
)
from verify_firmware import machine, verify, RETURN, OBJECT


def load_probe(emulator, path):
    with path.open('rb') as stream:
        elf = ELFFile(stream)
        if elf['e_machine'] != 'EM_ARM' or elf.little_endian is not True:
            raise ValueError('Expected little-endian ARM ELF')
        pages = set()
        for segment in elf.iter_segments():
            if segment['p_type'] != 'PT_LOAD':
                continue
            start, size = segment['p_vaddr'], segment['p_memsz']
            if not (0x08000000 <= start <= start + size <= 0x08100000 or
                    0x10000 <= start <= start + size <= 0x11000):
                raise ValueError('Probe segment outside permitted developer memory')
            for page in range(start & ~4095, (start + size + 4095) & ~4095, 4096):
                if page not in pages:
                    emulator.mem_map(page, 4096)
                    pages.add(page)
            emulator.mem_write(start, segment.data())
        symbols = elf.get_section_by_name('.symtab')
        return {name: symbols.get_symbol_by_name(name)[0]['st_value']
                for name in ('probe_platform', 'probe_blur')}


def run(emulator, address, *arguments):
    for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), arguments):
        emulator.reg_write(register, value)
    emulator.reg_write(UC_ARM_REG_SP, 0x207FF000)
    emulator.reg_write(UC_ARM_REG_LR, RETURN | 1)
    emulator.emu_start(address, RETURN, count=2000000)
    if emulator.reg_read(UC_ARM_REG_PC) != RETURN:
        raise ValueError('New ARM probe did not return within instruction bound')
    return emulator.reg_read(UC_ARM_REG_R0)


def reference_image():
    source = [((i * 37 + 19) % 256) for i in range(192)]
    small = [[[sum(source[((y*2+dy)*8+x*2+dx)*3+c]
                   for dy in range(2) for dx in range(2))
               for c in range(3)] for x in range(4)] for y in range(4)]
    small = [[[(n+2)//4 for n in pixel] for pixel in row] for row in small]
    blurred = [[[ (sum(small[min(3,max(0,y+dy))][min(3,max(0,x+dx))][c]
                        for dy in (-1,0,1) for dx in (-1,0,1))+4)//9
                  for c in range(3)] for x in range(4)] for y in range(4)]
    out = []
    for y in range(8):
        y0, fy = divmod(y*3, 7)
        for x in range(8):
            x0, fx = divmod(x*3, 7)
            for c in range(3):
                total = 0
                for dx, wx in ((0,7-fx),(1,fx)):
                    for dy, wy in ((0,7-fy),(1,fy)):
                        total += blurred[min(3,y0+dy)][min(3,x0+dx)][c]*wx*wy
                out.append((total+24)//49)
    return bytes(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('ap', type=Path)
    parser.add_argument('elf', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    ap = args.ap.read_bytes()
    report = verify(ap)  # Reject wrong bytes before executing firmware or probe.
    emulator = machine(ap)
    entries = load_probe(emulator, args.elf)
    event, output = OBJECT+128, OBJECT+256
    checks = 0
    for width,height,code,data in ((336,480,25,0x20061000),(480,336,52,0),(1,1,0,0x20062000)):
        emulator.mem_write(OBJECT,struct.pack('<ii',width,height))
        emulator.mem_write(event,struct.pack('<IIHHI',0,0,code,0,data))
        result = run(emulator,entries['probe_platform'],OBJECT,event,output)
        if result != 0 or struct.unpack('<4I',emulator.mem_read(output,16)) != (width,height,code,data):
            raise ValueError('New Rust -> native firmware ABI mismatch')
        checks += 1
    # A runtime fingerprint rejection is tested through compiled ARM code too.
    emulator.mem_write(0x0C0C0850,b'X')
    if run(emulator,entries['probe_platform'],OBJECT,event,output) != 2:
        raise ValueError('Changed build fingerprint accepted by new ARM adapter')
    checks += 1
    emulator.mem_write(0x0C0C0850,ap[0x850:0x851])
    if run(emulator,entries['probe_platform'],0,event,output) != 3:
        raise ValueError('Null display accepted by new ARM adapter')
    checks += 1
    if run(emulator,entries['probe_blur'],output) != 0:
        raise ValueError('ARM image pipeline returned an error')
    actual = bytes(emulator.mem_read(output,192))
    if actual != reference_image():
        raise ValueError('ARM image pipeline differs from independent Python oracle')
    report.update({
        'new_rust_abi_cases': checks, 'new_arm_image_bytes_compared':len(actual),
        'probe_elf_sha256':hashlib.sha256(args.elf.read_bytes()).hexdigest(),
        'image_sha256':hashlib.sha256(actual).hexdigest(),
        'probe_limits':'Developer-only; no registration, display rendering, GPU, transport or device performance validation.',
    })
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(f'Passed: {checks} new Rust/native ABI cases, 192 image bytes vs Python oracle; 16 native accessor checks.')


if __name__ == '__main__':
    main()
