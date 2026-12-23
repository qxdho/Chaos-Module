#!/usr/bin/env python3
"""BT client/pipe L1 addresses on real .043 bytes; static + Unicorn evidence.

Covers the three addresses the existing SPP probe does not: 0x0c3af1a9
(private BT IPC client constructor), 0x0c3a9cad (named-pipe open) and
0x0c3aa051 (async pipe close). It also compares the two candidate
"adapter getter" entries 0x0CA40F69 vs 0x0c3af1a9 by disassembling both
(the getter is a two-instruction global load; the constructor allocates).

Reuses tools/probe_nsh_spawn.py's Machine/seam unchanged; the existing probes
are not modified. Heap, libuv and IPC leaves stay explicit seams, so results
are host ABI evidence (L2), never on-device proof.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGE_CANDIDATES = [
    Path(os.environ.get('VELA_AP_BIN', '')),
    ROOT / 'research/firmware-3.101.043/043_ABI/executables/raw_arm_thumb/vela_ap.bin',
    ROOT.parent.parent / '.tools/firmware/vela_ap_3.101.043.bin',
]
SHA256 = '519307675665e4866d722a8119a98589c397b614ac3294cb87bfc86de45756ec'
BASE = 0x0C0C0000
PARAM = 0x20020000
RETURN = 0x201FF000
TASK = 0x20030000
GLOBAL_ADAPTER = 0x2013DBE4  # RAM slot read by 0x0CA40F69
LABEL_PREFIX = 'btprobe_'


def require(cond, msg):
    if not cond:
        raise AssertionError(msg)


def load_image():
    for path in IMAGE_CANDIDATES:
        if path and path.is_file():
            data = path.read_bytes()
            require(hashlib.sha256(data).hexdigest() == SHA256,
                    'wrong firmware: %s' % path)
            return path, data
    raise SystemExit('SKIP: vela_ap 3.101.043 image not found (set VELA_AP_BIN)')


# ---------------------------------------------------------------- static layer
def find_objdump():
    for name, env in (('llvm-objdump', 'OBJDUMP'), ('arm-none-eabi-objdump', 'OBJDUMP')):
        if os.environ.get(env):
            return os.environ[env]
        if shutil.which(name):
            return shutil.which(name)
    hits = sorted((ROOT.parent.parent / '.tools/llvm').glob('*/bin/llvm-objdump.exe'))
    return str(hits[-1]) if hits else None


def elf_for(data, va, entries, path):
    """Minimal ELF32 ET_REL so llvm-objdump can decode raw ARM Thumb bytes."""
    shstr = b'\x00.text\x00.symtab\x00.strtab\x00.shstrtab\x00'
    strtab = b'\x00'
    name_off = {}
    for name in ['$t'] + [e[0] for e in entries]:
        name_off[name] = len(strtab)
        strtab += name.encode() + b'\x00'
    syms = [struct.pack('<IIIBBH', 0, 0, 0, 0, 0, 0),
            struct.pack('<IIIBBH', name_off['$t'], va, 0, 0x00, 0, 1)]
    for name, addr, size in entries:
        syms.append(struct.pack('<IIIBBH', name_off[name], addr | 1, size, 0x12, 0, 1))
    symtab = b''.join(syms)
    off_text = 52
    off_sym = off_text + len(data)
    off_str = off_sym + len(symtab)
    off_shstr = off_str + len(strtab)
    body = data + symtab + strtab + shstr
    idx, pos = {}, 1
    for sec in (b'.text', b'.symtab', b'.strtab', b'.shstrtab'):
        idx[sec] = pos
        pos += len(sec) + 1
    shoff = 52 + len(body)
    pad = (-shoff) % 4
    shoff += pad
    ehdr = struct.pack('<16sHHIIIIIHHHHHH',
                       b'\x7fELF\x01\x01\x01' + bytes(9), 1, 40, 1, 0, 0, shoff,
                       0x05000000, 52, 0, 0, 40, 5, 4)
    secs = (bytes(40)
            + struct.pack('<IIIIIIIIII', idx[b'.text'], 1, 0x6, va, off_text,
                          len(data), 0, 0, 4, 0)
            + struct.pack('<IIIIIIIIII', idx[b'.symtab'], 2, 0, 0, off_sym,
                          len(symtab), 3, 2, 4, 16)
            + struct.pack('<IIIIIIIIII', idx[b'.strtab'], 3, 0, 0, off_str,
                          len(strtab), 0, 0, 1, 0)
            + struct.pack('<IIIIIIIIII', idx[b'.shstrtab'], 3, 0, 0, off_shstr,
                          len(shstr), 0, 0, 1, 0))
    path.write_bytes(ehdr + body + bytes(pad) + secs)


def disassemble(image, va, size, label, workdir, objdump):
    """Decode image[va:va+size] as Thumb; returns the objdump text or None."""
    if not objdump:
        return None
    data = image[va - BASE:va - BASE + size]
    elf = workdir / (LABEL_PREFIX + label + '.elf')
    log = workdir / (LABEL_PREFIX + label + '.txt')
    elf_for(data, va, [(label, va, size)], elf)
    args = [objdump, '-d', '--triple=thumbv7m-none-eabi', str(elf)]
    if 'arm-none-eabi-objdump' in objdump:  # GNU objdump needs the arch spelled out
        args = [objdump, '-D', '-b', 'binary', '-m', 'arm', '--start-address=0',
                '--stop-address=%d' % size, str(elf)]
    with open(log, 'w', encoding='utf-8') as fh:
        try:
            subprocess.run(args, stdout=fh, stderr=subprocess.STDOUT, check=False)
        except OSError as exc:
            fh.write('objdump failed: %s\n' % exc)
            return None
    text = log.read_text(errors='replace')
    return text if 'Disassembly' in text or ':' in text else None


def insn_words(image, va, count):
    return [struct.unpack_from('<H', image, va - BASE + 2 * i)[0] for i in range(count)]


def probe_static(image, workdir):
    """Entry comparison 0x0CA40F69 vs 0x0c3af1a9, plus entry fingerprints."""
    od = find_objdump()
    out = {}
    for label, va, size in (('getter_ca40f68', 0x0CA40F68, 0x18),
                            ('client_c3af1a8', 0x0C3AF1A8, 0x20),
                            ('open_c3a9cac', 0x0C3A9CAC, 0x30),
                            ('close_c3aa050', 0x0C3AA050, 0x20),
                            ('init_ca40ed4', 0x0CA40ED4, 0x40)):
        out[label] = disassemble(image, va, size, label, workdir, od)

    # 0x0CA40F69: push {r7}; ldr r3,[pc]; ldr r0,[r3]; bx lr  -> pure getter.
    require(insn_words(image, 0x0CA40F68, 3) == [0xB480, 0x4B03, 0xAF00],
            '0x0CA40F68 is not the two-instruction global load we expect')
    literal = struct.unpack_from('<I', image, 0x0CA40F78 - BASE)[0]
    require(literal == GLOBAL_ADAPTER,
            '0x0CA40F69 reads %#x, expected RAM slot %#x' % (literal, GLOBAL_ADAPTER))

    # 0x0c3af1a9: movs r0,#0xd4; bl calloc -> constructor with fixed client size.
    require(insn_words(image, 0x0C3AF1AC, 1) == [0x20D4],
            'client constructor does not size the allocation with #0xd4')

    # The module init at 0x0CA40ED4 calls 0x0c3af1a8 and stores its result into
    # the very slot 0x0CA40F69 returns: same object, getter vs constructor.
    init = image[0x0CA40ED4 - BASE:0x0CA40ED4 - BASE + 0x70]
    require(struct.unpack_from('<I', init, 0x0CA40F3C - 0x0CA40ED4)[0] == GLOBAL_ADAPTER,
            'init does not publish the client into the adapter slot')
    text = out['init_ca40ed4'] or ''
    for needle in ('c3af1a8', 'c3af26c', 'c3af3e8', 'c3af4f4'):
        require(needle in text.lower(), 'init does not reference %s' % needle)
    return out


# --------------------------------------------------------------- dynamic layer
def run_dynamic(image):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from probe_nsh_spawn import Machine, UC_ARM_REG_SP  # existing seam, unchanged

    m = Machine(image)
    allocs, frees, log = [], [], []

    def allocate():
        size = m.reg(0)
        ptr = 0x20040000 + sum(allocs) + 0x100
        allocs.append(size)
        m.u.mem_write(ptr, bytes(size & 0xFF))
        m.allocations[ptr] = (0x200D0000, size)
        return ptr

    m.hooks[0x0C1F90BC] = allocate
    m.hooks[0x0C1F903C] = allocate
    m.hooks[0x0C1F8FF8] = lambda: frees.append(m.reg(0)) or 0
    m.hooks[0x0C1F0D20] = lambda: log.append(tuple(m.reg(i) for i in range(4))) or 0
    m.hooks[0x0C3C42A4] = lambda: 0

    # --- 1. client constructor 0x0c3af1a9 -------------------------------
    ipc, reg = [], []
    m.hooks[0x0C3AC5E8] = lambda: ipc.append(tuple(m.reg(i) for i in range(4))) or 0
    m.hooks[0x0C2093EC] = lambda: TASK
    m.hooks[0x0C3AC53C] = lambda: log.append('cleanup') or 0
    m.hooks[0x0C3B17A4] = lambda: reg.append((tuple(m.reg(i) for i in range(4)),
                                             m.word(m.u.reg_read(UC_ARM_REG_SP)))) or 0
    client = m.call(0x0C3AF1A8)
    require(client != 0 and allocs[0] == 0xD4,
            'client must be a fresh 0xd4 allocation, got %r sizes=%r' % (client, allocs))
    require(client in m.allocations, 'constructor returned a pointer it did not allocate')
    require(ipc and ipc[0][0] == client, 'IPC client setup did not receive the new client')
    require(reg and reg[0][0][0] == client,
            'receive registration did not receive the new client as arg0')
    require(frees == [], 'constructor freed the client on the success path')

    # Failure path: registration reports an error -> client must be released.
    m.hooks[0x0C3B17A4] = lambda: 1
    allocs.clear()
    failed = m.call(0x0C3AF1A8)
    require(failed == 0, 'failed constructor must return NULL')
    require(frees == [client], 'failed constructor must free its client exactly once')

    # --- 2. pipe open 0x0c3a9cad ----------------------------------------
    m.hooks[0x0C3B17A4] = lambda: 0
    size_bytes = 0x258
    allocs.clear()
    frees.clear()
    uv_init, connect = [], []
    m.hooks[0x0C2E178C] = lambda: uv_init.append((m.reg(0), m.reg(1))) or 0
    m.hooks[0x0C2E1A30] = lambda: connect.append((m.reg(0), m.reg(1), m.reg(2),
                                                  m.reg(3))) or 0
    path = PARAM + 0x1000
    m.u.mem_write(path, b'bt_spp_0490\x00')
    cb, cookie = 0x201DF001, 0x201DF101
    pipe = m.call(0x0C3A9CAC, PARAM, path, cb, cookie)
    require(pipe != 0 and allocs == [size_bytes, 0x38],
            'open must allocate 0x258 then 0x38, got %r' % allocs)
    require(uv_init and uv_init[0] == (PARAM, pipe), 'uv init must get (loop, handle)')
    req, handle, got_path, _ignored = connect[0]
    require(handle == pipe, 'connect must get the pipe as its handle')
    require(m.cstr(got_path) == b'bt_spp_0490', 'path string was not forwarded')
    require(m.word(req) == pipe and m.word(req + 0x30) == cb and m.word(req + 0x34) == cookie,
            'connect request must keep handle/callback/cookie at +0/+0x30/+0x34')

    # NULL path is rejected before any allocation (defensive, no crash).
    allocs.clear()
    require(m.call(0x0C3A9CAC, PARAM, 0, cb, cookie) == 0, 'NULL path must return NULL')
    require(allocs == [], 'NULL path must not allocate')

    # --- 3. pipe close 0x0c3aa051 ---------------------------------------
    uv_close, cleanup = [], []
    m.hooks[0x0C2DB98C] = lambda: 0
    m.hooks[0x0C2DB874] = lambda: uv_close.append((m.reg(0), m.reg(1))) or 0
    m.hooks[0x0C3A9B6C] = lambda: cleanup.append(m.reg(0)) or 0
    frees.clear()
    m.call(0x0C3AA050, pipe)
    require(cleanup == [pipe], 'close must run its per-pipe cleanup once')
    require(uv_close and uv_close[0][0] == pipe,
            'close must hand the pipe to the async close (uv_close)')
    require(uv_close[0][1] % 2 == 1, 'close callback must be a Thumb function pointer')
    require(m.word(pipe) == pipe, 'close must self-link the handle while closing')
    require(frees == [], 'close must not free synchronously: libuv owns the lifetime')

    # NULL handle is a safe no-op, and already-closing handles are refused.
    uv_close.clear()
    cleanup.clear()
    m.call(0x0C3AA050, 0)
    require(uv_close == [] and cleanup == [], 'NULL close must be a no-op')
    m.hooks[0x0C2DB98C] = lambda: 1
    m.call(0x0C3AA050, pipe)
    require(uv_close == [] and cleanup == [], 'double close must not touch the handle again')
    return {'client': client, 'pipe': pipe, 'close_cb': uv_close and None}


def main():
    path, image = load_image()
    scratch = Path(os.environ.get('BT_PROBE_TMP') or
                   ROOT.parent.parent / '.tools/tmp')
    scratch.mkdir(parents=True, exist_ok=True)
    workdir = scratch
    global LABEL_PREFIX
    LABEL_PREFIX = 'btprobe%d_' % os.getpid()
    static = probe_static(image, workdir)
    for label in ('getter_ca40f68', 'client_c3af1a8', 'open_c3a9cac', 'close_c3aa050'):
        print('=== %s ===' % label)
        print(static[label] or 'NO DISASSEMBLER')

    try:
        run_dynamic(image)
    except SystemExit as exc:  # unicorn missing
        print('SKIP dynamic: %s' % exc)
        return 77
    print('image: %s (sha256 verified)' % path)
    print('PASS static: 0x0CA40F69 is `ldr r3,[pc]; ldr r0,[r3]` of RAM slot '
          '0x2013DBE4 (getter); 0x0c3af1a9 allocates 0xd4 and is the initializer '
          'target that publishes into that same slot (constructor).')
    print('PASS dynamic: client 0 args/0xd4 alloc/+IPC & receive registration/'
          'free only on failure; pipe open 4 args/0x258+0x38/NULL guard/'
          'callback+cookie at +0x30/+0x34; pipe close 1 arg/NULL safe/'
          'cleanup+uv_close(self-link), no synchronous free, double close refused.')
    print('NOT VERIFIED: real radio/adapter instance, real libuv pipe open success '
          'or failure, close with in-flight write, task-group/FD sharing, '
          'on-device behaviour.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
