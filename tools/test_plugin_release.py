"""Release identity, canonical CHX contract and failure boundary checks."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import build_plugin_release as release


class ReleaseTests(unittest.TestCase):
    def meta(self):
        return dict(id='test-plugin',name='测试插件',version='1.2.3',granted='1')

    def test_chx_matches_phone_canonical_schema_and_payload_digest(self):
        elf=b'\x7fELF'+bytes(60)
        packed=release.encode_pack(self.meta(),elf)
        self.assertEqual(packed[:4],b'CHX1')
        size,=struct.unpack_from('<I',packed,4)
        raw=packed[8:8+size]
        m=json.loads(raw)
        self.assertEqual(list(m),['version','id','name','versionName','kind','targets','capabilities','events','files'])
        self.assertEqual(m['kind'],'native')
        self.assertEqual(m['targets'],[dict(device='p67',firmware='3.101.043',entry='plugin.ko')])
        self.assertEqual(m['capabilities'],['ui.page'])
        self.assertEqual(m['files'],[dict(name='plugin.ko',size=64,digest=hashlib.sha256(elf).hexdigest())])
        self.assertEqual(packed[8+size:],elf)
        self.assertEqual(raw,json.dumps(m,ensure_ascii=False,separators=(',',':')).encode())
        self.assertEqual(packed,release.encode_pack(self.meta(),elf))

    def test_payload_limits_and_name_controls_fail_before_packaging(self):
        for elf in (b'not-an-elf',b'\x7fELF'+bytes(256*1024)):
            with self.assertRaises(ValueError): release.encode_pack(self.meta(),elf)
        with self.assertRaises(ValueError):
            release.encode_pack(dict(self.meta(),name='bad\nname'),b'\x7fELF')

    def test_catalog_contains_exact_elf_identity_and_rejects_duplicate_ids(self):
        r=dict(id='test-plugin',version='1.2.3',bytes=64,sha256='ab'*32)
        text=release.catalog([r]).decode()
        for value in ('test-plugin','1.2.3','size: 64','ab'*32): self.assertIn(value,text)
        with self.assertRaises(ValueError):release.catalog([r,r])

    def test_config_rejects_duplicates_and_invalid_native_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'plugin.cfg'
            path.write_text('id=test-plugin\nname=Test\nkind=native\nentry=plugin.ko\nversion=1.2.3\n',encoding='utf-8')
            self.assertEqual(release.config(path)['version'],'1.2.3')
            path.write_text(path.read_text()+'version=2.0.0\n')
            with self.assertRaises(ValueError):release.config(path)

    def test_existing_release_is_never_removed_or_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'release';out.mkdir();sentinel=out/'original';sentinel.write_bytes(b'keep')
            with self.assertRaises(FileExistsError):release.build(out)
            self.assertEqual(sentinel.read_bytes(),b'keep')

    def test_build_failure_never_publishes_completion_report(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'release'
            with patch.object(release,'run',side_effect=RuntimeError('compiler failed')):
                with self.assertRaises(RuntimeError):release.build(out)
            self.assertFalse((out/'release.json').exists())

    def test_verifier_detects_changed_host_elf_package_and_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder);plugin=out/'test-plugin';plugin.mkdir()
            elf=b'\x7fELF'+bytes(60);(plugin/'plugin.ko').write_bytes(elf)
            cfg='id=test-plugin\nname=Test\nkind=native\nentry=plugin.ko\nversion=1.2.3\ngranted=0\n'
            (plugin/'plugin.cfg').write_text(cfg,encoding='utf-8')
            meta=release.config(plugin/'plugin.cfg');packed=release.encode_pack(meta,elf)
            (out/'test.chx').write_bytes(packed);host=b'host-fixture';(out/'host.bin').write_bytes(host)
            r=dict(id='test-plugin',version='1.2.3',bytes=len(elf),sha256=release.digest(elf),
                   package='test.chx',package_sha256=release.digest(packed))
            cat=release.catalog([r]);(out/'official_plugins.rs').write_bytes(cat)
            report=dict(build_complete=True,target=release.TARGET,plugins=[r],catalog_sha256=release.digest(cat),
                        host=dict(file='host.bin',bytes=len(host),sha256=release.digest(host)))
            (out/'release.json').write_text(json.dumps(report))
            with patch.object(release,'OFFICIAL',('test',)):
                release.verify_release(out)
                for path in (out/'host.bin',plugin/'plugin.ko',out/'test.chx',out/'official_plugins.rs'):
                    original=path.read_bytes();path.write_bytes(original+b'changed')
                    with self.assertRaises(ValueError):release.verify_release(out)
                    path.write_bytes(original)
                report['host']['file']='../host.bin'
                (out/'release.json').write_text(json.dumps(report))
                with self.assertRaises(ValueError):release.verify_release(out)


if __name__=='__main__':unittest.main()
