"""Boundary checks for accidental source exposure and package replacement."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile
from export_handoff import export, SPEC_FILES


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'repo'
        self.handoff = self.repo / 'cleanroom' / 'handoff'
        self.handoff.mkdir(parents=True)
        (self.repo/'LICENSE').write_text('fixture-license',encoding='utf-8')
        for name in SPEC_FILES:
            (self.handoff/name).write_text('behavior-specification',encoding='utf-8')
        (self.handoff/'CACHE-ACCEPTANCE.json').write_text(json.dumps({
            'status':'draft-unreviewed','cases':[{'id':'CC-A01'}]}),encoding='utf-8')
        self.output = self.root / 'draft.zip'

    def test_unlisted_sources_history_and_audit_are_not_exported(self):
        for folder in (self.handoff,self.repo/'cleanroom'/'audit',self.repo/'.git',self.repo/'supervisor'):
            folder.mkdir(exist_ok=True)
            (folder/'private.rs').write_text('MUST-NOT-BE-EXPORTED',encoding='utf-8')
        export(self.repo,self.output)
        with ZipFile(self.output) as archive:
            self.assertEqual(set(archive.namelist()),set(SPEC_FILES)|{'LICENSE','MANIFEST.json'})
            for name in archive.namelist():
                self.assertNotIn(b'MUST-NOT-BE-EXPORTED',archive.read(name))
            manifest=json.loads(archive.read('MANIFEST.json'))
            self.assertEqual(manifest['review_status'],'draft-unreviewed')
            self.assertFalse(manifest['is_cleanroom_certification'])
            for name,expected in manifest['files'].items():
                data=archive.read(name)
                self.assertEqual(hashlib.sha256(data).hexdigest(),expected['sha256'])
                self.assertEqual(len(data),expected['bytes'])

    def test_existing_package_is_never_overwritten(self):
        self.output.write_bytes(b'approved-existing-package')
        with self.assertRaises(FileExistsError):
            export(self.repo,self.output)
        self.assertEqual(self.output.read_bytes(),b'approved-existing-package')

    def test_missing_spec_fails_before_creating_package(self):
        (self.handoff/SPEC_FILES[0]).unlink()
        with self.assertRaises(ValueError):
            export(self.repo,self.output)
        self.assertFalse(self.output.exists())

    def test_review_status_cannot_be_promoted_by_packaging(self):
        (self.handoff/'CACHE-ACCEPTANCE.json').write_text(json.dumps({
            'status':'approved','cases':[{'id':'CC-A01'}]}),encoding='utf-8')
        with self.assertRaises(ValueError):
            export(self.repo,self.output)
        self.assertFalse(self.output.exists())

    def test_same_inputs_produce_identical_packages(self):
        digest=export(self.repo,self.output)
        other=self.root/'second.zip'
        self.assertEqual(digest,export(self.repo,other))
        self.assertEqual(self.output.read_bytes(),other.read_bytes())


if __name__ == '__main__':
    unittest.main()
