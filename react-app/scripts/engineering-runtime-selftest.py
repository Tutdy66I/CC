"""Negative checks for the engineering inventory and its archived reference."""
import copy
import importlib.util
import pathlib
import shutil
import tempfile
import unittest
from unittest import mock


spec = importlib.util.spec_from_file_location('engineering', pathlib.Path(__file__).with_name('engineering-runtime.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class InventoryChecks(unittest.TestCase):
    def setUp(self):
        self.expected = m.lock()
        self.origin = m.provenance()

    def test_missing_source(self):
        with self.assertRaises(FileNotFoundError):
            m.frozen.validate_files({'scripts/engineering-absent.py': '0' * 64})

    def test_wrong_source_and_lock_digest(self):
        for path in ('src/lib/fft.ts', 'package-lock.json'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'source digest mismatch'):
                m.frozen.validate_files({path: '0' * 64})

    def test_invalid_source_path_or_json(self):
        with self.assertRaisesRegex(ValueError, 'invalid manifest path'):
            m.frozen.validate_files({'../outside': '0' * 64})
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            m.parse(b'{"x":1,"x":2}')

    def test_wrong_runtime(self):
        node, python = {'node': '24', 'sha256': 'expected'}, {'version': '3.14'}
        for current in ({'node': '23', 'sha256': 'expected'}, {'node': '24', 'sha256': 'wrong'}):
            with self.assertRaisesRegex(ValueError, 'runtime identity mismatch'):
                m.check_runtime({'node': current, 'python': python}, node, python)
        with self.assertRaisesRegex(ValueError, 'runtime identity mismatch'):
            m.check_runtime({'node': node, 'python': {'version': '3.12'}}, node, python)

    def test_wrong_or_missing_dependency(self):
        for path, error in [('typescript', 'installed version mismatch'), ('engineering-absent', 'missing locked package')]:
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, error):
                m.frozen.installed_packages({'packages': {'node_modules/' + path: {'version': '0.0.0'}}})

    def test_graph_missing_or_extra_and_wrong_compile(self):
        original = self.expected['nodeGraph']
        for edges in (original['edges'][:-1], original['edges'] + [{'from': 'another', 'to': 'file'}]):
            with self.assertRaisesRegex(ValueError, 'static import graph changed'):
                m.frozen.validate_graph(original, {**original, 'edges': edges})
        with self.assertRaisesRegex(ValueError, 'compiled output mismatch'):
            m.frozen.validate_compiled('example.js', b'expected', b'mutated')

    def test_normalized_dependency_order_and_change(self):
        p = {'installed': [{'path': 'a', 'version': '1'}, {'path': 'b', 'version': '2'}],
             'missingOptional': ['z', 'x']}
        rev = {k: list(reversed(v)) for k, v in copy.deepcopy(p).items()}
        self.assertEqual(m.frozen.deterministic_packages(p), m.frozen.deterministic_packages(rev))
        rev['installed'][0]['version'] = 'changed'
        self.assertNotEqual(m.frozen.deterministic_packages(p), m.frozen.deterministic_packages(rev))

    def test_tampered_archive_and_wrong_archive_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'data.zip'
            path.write_bytes((m.ROOT / 'historical-v15-runtime.zip').read_bytes() + b'changed')
            with self.assertRaisesRegex(ValueError, 'historical ZIP digest mismatch'):
                m.verify_history(self.expected, path)
            with self.assertRaisesRegex(ValueError, 'historical ZIP digest mismatch'):
                m.verify_history(self.expected, m.OUT / 'current/manifest.json')

    def test_mix_run_or_evidence_and_refuse_reuse(self):
        stale = {**self.origin, 'runId': 'another-run'}
        name = 'numeric'
        path, _, marker = m.INPUTS[name]
        staged = m.OUT / (name + '.json')
        with tempfile.TemporaryDirectory() as tmp:
            mock_out = pathlib.Path(tmp)
            with mock.patch.object(m, 'OUT', mock_out):
                m.write_json(mock_out / staged.name, m.receipt(path, marker, stale))
                with self.assertRaisesRegex(ValueError, 'provenance mismatch'):
                    m.verify_input(name, self.origin)
                with self.assertRaisesRegex(ValueError, 'refusing existing'):
                    m.produce(name, self.origin)

    def test_failed_inventory_retains_error_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp)
            with mock.patch.object(m, 'OUT', out), mock.patch.object(
                    m, 'run_current', side_effect=ValueError('current inventory failed')):
                with self.assertRaisesRegex(ValueError, 'current inventory failed'):
                    m.current(self.expected, self.origin)
                with self.assertRaises(FileExistsError):
                    m.current(self.expected, self.origin)
            self.assertEqual(m.read_json(out / 'current/audit.exit.json'), {'exitCode': 1})
            self.assertIn('current inventory failed', (out / 'current/audit.stderr.txt').read_text())
            self.assertTrue((out / 'current/manifest.json').is_file())

    def test_mutated_expectation_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / 'expected-v1.json').write_bytes(b'{}')
            shutil.copyfile(m.ROOT / 'expected-v1.sha256', root / 'expected-v1.sha256')
            with mock.patch.object(m, 'ROOT', root), self.assertRaisesRegex(ValueError, 'expectation digest mismatch'):
                m.lock()


class EvidenceChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = pathlib.Path(self.temp.name) / 'copy'
        shutil.copytree(m.OUT / 'current', self.out)
        self.origin = m.provenance()
        self.manifest = self.out / 'manifest.json'

    def test_real_artifact_and_wrong_origin(self):
        self.assertEqual(m.check_output(self.out, self.origin)['status'], 'unresolved')
        with self.assertRaisesRegex(ValueError, 'output provenance mismatch'):
            m.check_output(self.out, {**self.origin, 'candidate': '0' * 40})

    def test_tampered_file_missing_file_and_unlisted_file(self):
        one = self.out / 'audit.stdout.json'
        old = one.read_bytes()
        one.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            m.check_output(self.out, self.origin)
        one.unlink()
        with self.assertRaisesRegex(ValueError, 'missing'):
            m.check_output(self.out, self.origin)
        one.write_bytes(old)
        (self.out / 'unlisted.txt').write_text('extra', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'unexpected'):
            m.check_output(self.out, self.origin)

    def test_bad_manifest_entries(self):
        original = m.read_json(self.manifest)
        for operation, reason in [('duplicate', 'duplicate'), ('escape', 'invalid'),
                                  ('missing', 'file set mismatch'), ('digest', 'digest mismatch')]:
            with self.subTest(operation=operation):
                data = copy.deepcopy(original)
                entries = data['files']
                if operation == 'duplicate':
                    entries.append(copy.deepcopy(entries[0]))
                elif operation == 'escape':
                    entries[0]['name'] = '../outside'
                elif operation == 'missing':
                    entries.pop()
                else:
                    entries[0]['sha256'] = '0' * 64
                m.write_json(self.manifest, data)
                with self.assertRaisesRegex(ValueError, reason):
                    m.check_output(self.out, self.origin)

    def test_frozen_output_cannot_pass_current(self):
        import zipfile
        with zipfile.ZipFile(m.ROOT / 'historical-v15-runtime.zip') as archive:
            for name in m.frozen.EXPECTED_OUTPUTS | {'manifest.json'}:
                (self.out / name).write_bytes(archive.read(name))
        m.frozen.verify_output_manifest(self.out)
        with self.assertRaisesRegex(ValueError, 'engineering output provenance mismatch'):
            m.check_output(self.out, self.origin)


if __name__ == '__main__':
    unittest.main()
