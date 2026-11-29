#!/usr/bin/env python3
"""Export only reviewed-path draft specifications, never repository contents.

An allowlisted path is not a claim of independent content review. Packages remain
explicitly unreviewed until a separate reviewer signs off outside this script.
"""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

SPEC_FILES = ('START-HERE.md', 'CACHE-CLEANING.md', 'CACHE-ACCEPTANCE.json')


def inputs(repo):
    repo = repo.resolve()
    files = {}
    for name in SPEC_FILES:
        path = repo / 'cleanroom' / 'handoff' / name
        if path.is_symlink() or path.resolve() != path or not path.is_file():
            raise ValueError(f'Expected plain specification file: {name}')
        files[name] = path.read_bytes()
    license_path = repo / 'LICENSE'
    if license_path.is_symlink() or not license_path.is_file():
        raise ValueError('Missing repository license')
    files['LICENSE'] = license_path.read_bytes()
    cases = json.loads(files['CACHE-ACCEPTANCE.json'])
    if cases.get('status') != 'draft-unreviewed':
        raise ValueError('Exporter cannot grant a review status')
    ids = [case['id'] for case in cases['cases']]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError('Missing or duplicate acceptance cases')
    return files


def export(repo, output):
    files = inputs(repo)
    manifest = {
        'schema': 1,
        'review_status': 'draft-unreviewed',
        'scope': 'external-implementation-replacement-only; no extension architecture',
        'contains_implementation': False,
        'is_cleanroom_certification': False,
        'files': {name: {'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
                  for name,data in sorted(files.items())},
    }
    files['MANIFEST.json'] = (json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    # Exclusive creation prevents silently replacing an already reviewed package.
    # Never recurse over handoff/ or export audit/, source, history or caches.
    with output.open('xb') as stream:
        with ZipFile(stream,'w') as archive:
            for name,data in sorted(files.items()):
                info = ZipInfo(name)
                info.compress_type = ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                archive.writestr(info,data)
    return hashlib.sha256(output.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    digest = export(Path(__file__).resolve().parent.parent,args.output)
    print(f'Draft only, not reviewed or certified: {args.output}')
    print(f'SHA-256: {digest}')


if __name__ == '__main__':
    main()
