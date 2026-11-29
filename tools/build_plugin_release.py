#!/usr/bin/env python3
"""Build paired native plugins and host; keep exact release hashes together.

CHX encoding follows chaos-bandpack/flutter-sync/lib/pack/chaos_plugin_pack.dart.
Only built-in official IDs are packaged; no runtime trust gate is weakened.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
TARGET = '10p-3.101.043'
OFFICIAL = ('bluetooth_pan','blur_buffers','cc_atlas',
            'file_manager','floating_ball','nsh_terminal','s541_launcher')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def config(path):
    result = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line or line.startswith('#'): continue
        key, value = line.split('=',1)
        if key in result: raise ValueError(f'Duplicate config key: {key}')
        result[key] = value
    if result.get('kind') != 'native' or result.get('entry') != 'plugin.ko':
        raise ValueError('Official plugin must be native plugin.ko')
    if not re.fullmatch(r'[a-z][a-z0-9-]{1,31}',result['id']): raise ValueError('Invalid ID')
    if not re.fullmatch(r'[0-9]{1,3}(\.[0-9]{1,3}){1,2}',result['version']): raise ValueError('Invalid version')
    return result


def encode_pack(meta, elf):
    if not elf.startswith(b'\x7fELF') or not 0 < len(elf) <= 256*1024:
        raise ValueError('Invalid native payload')
    # Native plugin.cfg is reconstructed by the phone; it is not a pack asset.
    caps = ['ui.page'] if int(meta.get('granted','0')) & 1 else []
    manifest = dict(version=1,id=meta['id'],name=meta['name'],versionName=meta['version'],
                    kind='native',targets=[dict(device='p67',firmware='3.101.043',entry='plugin.ko')],
                    capabilities=caps,events=[],files=[dict(name='plugin.ko',size=len(elf),digest=digest(elf))])
    # Metadata accepted here has no controls; Dart's canonical quoting is UTF-8.
    if any(ord(c)<32 for c in meta['name']): raise ValueError('Control in name')
    raw=json.dumps(manifest,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    if len(raw)>16384: raise ValueError('Manifest too large')
    return b'CHX1'+struct.pack('<I',len(raw))+raw+elf


def catalog(records):
    if len(records)>32 or len({r['id'] for r in records})!=len(records):
        raise ValueError('Duplicate IDs or too many official modules')
    lines=['// Generated from exact release ELF payloads. Do not edit.',
           'const OFFICIAL: &[OfficialModule] = &[']
    for r in records:
        lines.append('    OfficialModule { id: b"%s", version: b"%s", size: %d, digest: hex_digest(b"%s") },'
                     %(r['id'],r['version'],r['bytes'],r['sha256']))
    return ('\n'.join(lines+["];",''])).encode('utf-8')


def run(args,env=None):
    print('+ '+' '.join(map(str,args)),flush=True)
    subprocess.run(list(map(str,args)),cwd=ROOT,env=env,check=True)


def build(out):
    # Never reuse an old release or remove a caller-selected directory.
    out.mkdir(parents=True,exist_ok=False)
    records=[]
    for name in OFFICIAL:
        source=ROOT/'plugins'/name
        meta=config(source/'plugin.cfg')
        folder=out/meta['id'];folder.mkdir()
        args=[sys.executable,ROOT/'tools/build_plugin.py',source/'plugin.c',
              '--id',meta['id'],'--version',meta['version'],'--target',TARGET,'--out',folder/'plugin.ko']
        if (source/'Cargo.toml').exists():
            package=tomllib.loads((source/'Cargo.toml').read_text(encoding='utf-8'))['package']['name']
            run(['cargo','build','--release','--locked','--manifest-path',source/'Cargo.toml',
                 '--target','thumbv8m.main-none-eabi','--target-dir',source/'target'])
            args += ['--archive',source/'target/thumbv8m.main-none-eabi/release'/('lib'+package+'.a')]
        run(args)
        elf=(folder/'plugin.ko').read_bytes()
        from build_plugin import section_sizes
        sections=section_sizes(folder/'plugin.ko')
        packed=encode_pack(meta,elf)
        chx=out/('chaos-plugin-'+meta['id']+'-'+meta['version']+'.chx')
        chx.write_bytes(packed)
        shutil.copyfile(source/'plugin.cfg',folder/'plugin.cfg')
        records.append(dict(id=meta['id'],version=meta['version'],bytes=len(elf),sha256=digest(elf),
                            static_bytes=sections.get('.bss',0)+sections.get('.data',0),
                            package=chx.name,package_sha256=digest(packed)))
    identity=out/'official_plugins.rs';identity.write_bytes(catalog(records))
    env=dict(os.environ,CHAOS_PLUGIN_CATALOG_PATH=str(identity))
    run([sys.executable,ROOT/'tools/build.py','--firmware',TARGET],env=env)
    # Catch accidentally cached/old host output even when the build exits zero.
    host_elf=(ROOT/'dist'/TARGET/'chaos_sup.ko').read_bytes()
    for record in records:
        if bytes.fromhex(record['sha256']) not in host_elf:
            raise ValueError(f"Host does not contain paired identity: {record['id']}")
    host=ROOT/'dist'/TARGET/'chaos-installer-10p-3.101.043.bin'
    shutil.copyfile(host,out/host.name)
    shutil.copyfile(ROOT/'LICENSE',out/'LICENSE')
    report=dict(schema=1,target=TARGET,build_complete=True,hardware_verified=False,
                feature_scope='P0/P1 optional modules; fonts, icons, quick app management and connection logs built into host',plugins=records,
                host=dict(file=host.name,bytes=host.stat().st_size,sha256=digest(host.read_bytes())),
                catalog_sha256=digest(identity.read_bytes()))
    (out/'release.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f'Paired release built: {out}',flush=True)


def verify_release(out):
    report=json.loads((out/'release.json').read_text(encoding='utf-8'))
    if report.get('build_complete') is not True or report.get('target')!=TARGET:
        raise ValueError('Incomplete or foreign release')
    def read_leaf(leaf):
        if Path(leaf).name!=leaf or '/' in leaf or '\\' in leaf:
            raise ValueError('Non-leaf release filename')
        return (out/leaf).read_bytes()
    host=read_leaf(report['host']['file'])
    if len(host)!=report['host']['bytes'] or digest(host)!=report['host']['sha256']:
        raise ValueError('Host digest mismatch')
    ids=[]
    for r in report['plugins']:
        if not re.fullmatch(r'[a-z][a-z0-9-]{1,31}',r['id']):raise ValueError('Invalid ID')
        ids.append(r['id'])
        elf=(out/r['id']/'plugin.ko').read_bytes()
        cfg=config(out/r['id']/'plugin.cfg')
        if (cfg['id'],cfg['version'])!=(r['id'],r['version']):raise ValueError('Config identity mismatch')
        if len(elf)!=r['bytes'] or digest(elf)!=r['sha256']:raise ValueError('ELF digest mismatch')
        packed=read_leaf(r['package'])
        if digest(packed)!=r['package_sha256'] or packed!=encode_pack(cfg,elf):
            raise ValueError('CHX identity or canonical payload mismatch')
    if len(ids)!=len(set(ids)) or len(ids)!=len(OFFICIAL):raise ValueError('Missing/duplicate plugins')
    source=(out/'official_plugins.rs').read_bytes()
    if source!=catalog(report['plugins']) or digest(source)!=report['catalog_sha256']:
        raise ValueError('Host catalog mismatch')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True,help='New output directory; must not exist')
    parser.add_argument('--verify',action='store_true',help='Verify an existing paired release without rebuilding')
    args=parser.parse_args()
    out=args.out.resolve()
    if not args.verify:build(out)
    verify_release(out)
    print('Verified paired host, configs, ELF, canonical CHX and catalog digests.')


if __name__=='__main__': main()
