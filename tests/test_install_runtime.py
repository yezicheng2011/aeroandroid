"""The bundled Android installer reports progress and checks pinned bytes."""
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('install_runtime', ROOT / 'scripts/install-runtime.py')
install_runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install_runtime)


class Body:
    def __init__(self, data):
        self.data = data
        self.headers = {'Content-Length': str(len(data))}
        self._pos = 0

    def read(self, count):
        chunk = self.data[self._pos:self._pos + count]
        self._pos += count
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def progress_values(text):
    values = []
    for line in text.splitlines():
        if line.startswith('AERO_PROGRESS\t'):
            values.append(float(line.split('\t', 2)[1]))
    return values


class InstallRuntimeTests(unittest.TestCase):
    def test_status_cli_reports_a_missing_runtime(self):
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, str(ROOT / 'scripts/install-runtime.py'),
                                   'status', '--root', folder],
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(json.loads(done.stdout)['installed'])

    def test_install_refuses_to_start_without_the_license_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, str(ROOT / 'scripts/install-runtime.py'),
                                   'install', '--root', folder, '--cache', folder, '--mirror', 'global'],
                                  capture_output=True, text=True, timeout=30)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('license', done.stderr.lower())

    def test_progress_advances_and_a_bad_mirror_falls_back(self):
        good = b'android-runtime-bytes'
        digest = hashlib.sha256(good).hexdigest()
        official = 'https://dl.google.com/android/repository/runtime.zip'
        mirrored = 'https://mirrors.cloud.tencent.com/AndroidSDK/runtime.zip'
        seen = []

        def opener(request, timeout=60):
            seen.append(request.full_url)
            if request.full_url == mirrored:
                return Body(b'tampered')
            if request.full_url == official:
                return Body(good)
            raise AssertionError(request.full_url)

        lock = {'android': 17, 'archives': [
            {'name': 'runtime.zip', 'url': official, 'relative_path': 'sdk-macos/runtime.zip',
             'sha256': digest, 'kind': 'python'}]}
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder)
            errors = io.StringIO()
            with redirect_stderr(errors):
                install_runtime.download_runtime(lock, cache, 'cn', include_catalogs=False, opener=opener)
            self.assertEqual((cache / 'sdk-macos/runtime.zip').read_bytes(), good)
        self.assertEqual(seen[0], mirrored)
        self.assertIn(official, seen)
        values = progress_values(errors.getvalue())
        self.assertGreaterEqual(len(values), 2)
        self.assertLessEqual(values[0], values[-1])
        self.assertGreater(values[-1], 0)

    def test_a_verified_file_is_not_downloaded_again(self):
        payload = b'cached'
        digest = hashlib.sha256(payload).hexdigest()
        official = 'https://example.invalid/cached.zip'

        def opener(_request, timeout=60):
            raise AssertionError('cached file should not be fetched')

        lock = {'android': 17, 'archives': [
            {'name': 'cached.zip', 'url': official, 'relative_path': 'sdk-macos/cached.zip',
             'sha256': digest, 'kind': 'jdk'}]}
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder)
            dest = cache / 'sdk-macos/cached.zip'
            dest.parent.mkdir(parents=True)
            dest.write_bytes(payload)
            errors = io.StringIO()
            with redirect_stderr(errors):
                install_runtime.download_runtime(lock, cache, 'global', include_catalogs=False, opener=opener)
        self.assertIn('Already downloaded', errors.getvalue())

    def test_license_text_comes_from_the_catalog(self):
        xml = b'<repository><license id="android-sdk-license">Be kind.</license></repository>'
        official = install_runtime.GOOGLE_BASE + 'repository2-3.xml'

        def opener(request, timeout=60):
            self.assertEqual(request.full_url, official)
            return Body(xml)

        with tempfile.TemporaryDirectory() as folder:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                install_runtime.cmd_license(Path(folder), 'global', opener=opener)
        self.assertEqual(out.getvalue().strip(), 'Be kind.')
        self.assertIn('AERO_MIRROR\tglobal', err.getvalue())
        self.assertTrue(progress_values(err.getvalue()))

    def test_disk_check_rejects_an_impossible_requirement(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, 'free disk'):
                install_runtime.ensure_space(Path(folder), gigabytes=10 ** 9)

    def test_offline_license_checks_the_local_cache_without_choosing_a_mirror(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder)
            lock = cache / 'runtime-lock.json'
            lock.write_text(json.dumps({'archives': [{
                'relative_path': 'android/image.zip',
                'sha256': hashlib.sha256(b'valid image').hexdigest(),
            }]}))
            metadata = cache / 'sdk-macos'
            metadata.mkdir()
            (metadata / 'repository2-3.xml').write_text(
                '<repository><license id="android-sdk-license">Local terms.</license></repository>')
            (metadata / 'images2-3.xml').write_text('<repository/>')
            args = ['license', '--offline', '--cache', folder]
            with (
                patch.object(install_runtime, 'lock_path', return_value=lock),
                patch.object(install_runtime.mirror, 'choose_mirror') as choose_mirror,
                patch.object(install_runtime.urllib.request, 'urlopen') as urlopen,
                redirect_stdout(io.StringIO()) as out,
                redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(install_runtime.main(args), 1)
                self.assertIn('Missing runtime archive for this Mac', err.getvalue())
                self.assertEqual(out.getvalue(), '')
                (cache / 'android').mkdir()
                image = cache / 'android/image.zip'
                image.write_bytes(b'damaged')
                self.assertEqual(install_runtime.main(args), 1)
                self.assertIn('Checksum mismatch: image.zip', err.getvalue())
                self.assertEqual(out.getvalue(), '')
                image.write_bytes(b'valid image')
                self.assertEqual(install_runtime.main(args), 0)
                self.assertEqual(out.getvalue().strip(), 'Local terms.')
                self.assertEqual(install_runtime.main(['verify', '--cache', folder]), 0)
                self.assertIn('Offline runtime verified', out.getvalue())
                choose_mirror.assert_not_called()
                urlopen.assert_not_called()

    def test_offline_install_requires_acceptance_and_uses_only_the_selected_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'runtime-cache'
            root = Path(folder) / 'installation'
            lock = root.with_suffix('.json')
            lock.write_text('{}')
            args = ['install', '--offline', '--cache', str(cache), '--root', str(root)]
            with (
                patch.object(install_runtime, 'lock_path', return_value=lock),
                patch.object(install_runtime.mirror, 'choose_mirror') as choose_mirror,
                patch.object(install_runtime, 'download_runtime') as download,
                patch.object(install_runtime, 'ensure_space') as ensure_space,
                patch.object(install_runtime, 'cmd_install') as install,
                redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(install_runtime.main(args), 1)
                self.assertIn('Accept the Android SDK license', err.getvalue())
                self.assertEqual(install_runtime.main(args + ['--accept-sdk-license']), 0)
                choose_mirror.assert_not_called()
                download.assert_not_called()
                ensure_space.assert_called_once_with(root)
                install.assert_called_once_with(cache, root, lock)


if __name__ == '__main__':
    unittest.main()
