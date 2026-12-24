import contextlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
import zipfile
import json
import hashlib
import sys
from unittest.mock import patch, Mock
from xml.dom import minidom

MODULE = Path(__file__).resolve().parents[1] / 'scripts/setup-offline-mac.py'
spec = importlib.util.spec_from_file_location('installer', MODULE)
installer = importlib.util.module_from_spec(spec); spec.loader.exec_module(installer)

class EditionTests(unittest.TestCase):
    def test_default_archives_exclude_extensions_for_both_architectures(self):
        for name in ('runtime-lock.json', 'runtime-lock-x86_64.json'):
            lock = json.loads((MODULE.parent / name).read_text())
            selected = installer.selected_archives(lock)
            self.assertTrue(selected)
            self.assertTrue(all(not item['relative_path'].startswith('provision/') for item in selected))
            self.assertTrue(any(item.get('kind') == 'jdk' for item in selected))
            full = installer.selected_archives(lock, graphics_only=False)
            self.assertTrue(any(item.get('kind') == 'magisk' for item in full))
            self.assertTrue(any(item.get('kind') == 'vector' for item in full))
            with patch.dict('os.environ', {'AEROANDROID_ARM_TRANSLATION': '0'}):
                self.assertFalse(any(item.get('kind') == 'arm_translation'
                                     for item in installer.selected_archives(lock, graphics_only=False)))

    def test_cli_defaults_to_aosp_and_explicitly_allows_gpl_opt_in(self):
        for options, expected in (([], True), (['--graphics-only'], True), (['--with-gpl'], False)):
            with tempfile.TemporaryDirectory() as folder, self.subTest(options=options):
                with patch.object(sys, 'argv', [str(MODULE), folder, '--root', folder] + options), \
                     patch.object(installer.platform, 'system', return_value='Darwin'), \
                     patch.object(installer.shutil, 'disk_usage', return_value=Mock(free=100 * 1024**3)), \
                     patch.object(installer.subprocess, 'run'), patch.object(installer, 'install') as install:
                    installer.main()
                    self.assertEqual(install.call_args.kwargs['graphics_only'], expected)

    def test_a_damaged_install_marker_means_install_again_not_a_dead_end(self):
        lock = {'android': 17, 'archives': []}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for tool in ('sdk/emulator/emulator', 'runtime/bin/scrcpy'):
                (root / tool).parent.mkdir(parents=True); (root / tool).touch()
            marker = root / 'installed-runtime.json'
            self.assertFalse(installer.runtime_installed(root, lock))            # no marker yet
            # A crash or a full disk while the marker was written leaves it empty or cut short. Every later
            # install then stopped with "Expecting value: line 1 column 1 (char 0)" until the file was deleted.
            for damaged in ('', '{"fingerprint": "abc', '[]', 'null'):
                marker.write_text(damaged)
                self.assertFalse(installer.runtime_installed(root, lock), damaged)
            marker.write_text(json.dumps({'fingerprint': installer.runtime_fingerprint(lock)}))
            self.assertTrue(installer.runtime_installed(root, lock))

    def test_aosp_installs_from_a_cache_without_any_provisioning_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'installation'; cache = Path(directory) / 'cache'
            metadata = cache / 'sdk-macos'; metadata.mkdir(parents=True)
            (metadata / 'repository2-3.xml').write_text('<repository><license id="android-sdk-license">Terms</license></repository>')
            archive = cache / 'runtime.bin'; archive.write_bytes(b'runtime')
            lock = {'android': 17, 'archives': [
                {'relative_path': 'runtime.bin', 'kind': 'python', 'sha256': hashlib.sha256(b'runtime').hexdigest()},
                {'relative_path': 'provision/Magisk.apk', 'kind': 'magisk', 'sha256': 'not-downloaded'},
                {'relative_path': 'provision/Vector.zip', 'kind': 'vector', 'sha256': 'not-downloaded'}]}
            java_home = root / 'runtime/java/jdk/Contents/Home'; java_home.mkdir(parents=True)
            (root / 'config.json').write_text(json.dumps({'android': 17, 'image_tag': 'default', 'magisk_ramdisk': 'old-root.img'}))
            with patch.object(installer, 'runtime_installed', return_value=True), \
                 patch.object(installer, 'package_records', return_value=[]), \
                 patch.object(installer.subprocess, 'run') as run:
                installer.install(cache, root, lock, accept_licenses=True, build=False)
            self.assertNotIn('magisk_ramdisk', json.loads((root / 'config.json').read_text()))
            self.assertEqual(run.call_count, 1)
            self.assertIn('create', run.call_args.args[0])
            self.assertFalse((cache / 'provision').exists())

    def test_runtime_only_install_primes_without_rebuilding_the_mac_app(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'installation'; cache = Path(directory) / 'cache'
            metadata = cache / 'sdk-macos'; metadata.mkdir(parents=True)
            (metadata / 'repository2-3.xml').write_text('<repository><license id="android-sdk-license">Terms</license></repository>')
            archive = cache / 'runtime.bin'; archive.write_bytes(b'runtime')
            lock = {'android': 17, 'archives': [
                {'relative_path': 'runtime.bin', 'kind': 'python', 'sha256': hashlib.sha256(b'runtime').hexdigest()}]}
            java_home = root / 'runtime/java/jdk/Contents/Home'; java_home.mkdir(parents=True)
            (root / 'config.json').write_text(json.dumps({'android': 17, 'image_tag': 'default'}))
            with patch.object(installer, 'runtime_installed', return_value=True), \
                 patch.object(installer, 'package_records', return_value=[]), \
                 patch.object(installer.subprocess, 'run', return_value=Mock(returncode=0)) as run:
                installer.install(cache, root, lock, accept_licenses=True, build=False, prime_snapshot=True)
            commands = [' '.join(call.args[0]) for call in run.call_args_list]
            self.assertTrue(any('create' in command for command in commands))
            self.assertTrue(any('prime' in command for command in commands))
            self.assertFalse(any('build-mac.sh' in command for command in commands))

    def test_runtime_only_cli_skips_swift_and_asks_for_a_snapshot(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(sys, 'argv', [str(MODULE), folder, '--root', folder, '--runtime-only', '--accept-sdk-license']), \
             patch.object(installer.platform, 'system', return_value='Darwin'), \
             patch.object(installer.shutil, 'disk_usage', return_value=Mock(free=100 * 1024**3)), \
             patch.object(installer.subprocess, 'run') as run, \
             patch.object(installer, 'install') as install:
            installer.main()
        self.assertEqual(run.call_count, 0)
        self.assertFalse(install.call_args.kwargs['build'])
        self.assertTrue(install.call_args.kwargs['prime_snapshot'])
        self.assertTrue(install.call_args.kwargs['graphics_only'])

class ArchiveTests(unittest.TestCase):
    def test_valid_package_layout_and_executable_bits(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); archive = root / 'tools.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                item = zipfile.ZipInfo('tools/bin/adb'); item.external_attr = 0o100755 << 16; z.writestr(item, 'executable')
            installer.extract_zip(archive, root / 'output')
            self.assertEqual((root / 'output/bin/adb').read_text(), 'executable')
            self.assertEqual((root / 'output/bin/adb').stat().st_mode & 0o777, 0o755)
    def test_zip_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); archive = root / 'bad.zip'
            with zipfile.ZipFile(archive, 'w') as z: z.writestr('tools/../../outside', 'bad')
            with self.assertRaisesRegex(RuntimeError, 'Unsafe ZIP'): installer.extract_zip(archive, root / 'output')
            self.assertFalse((root / 'outside').exists())
    def test_unexpected_multiple_roots_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); archive = root / 'bad.zip'
            with zipfile.ZipFile(archive, 'w') as z: z.writestr('one/file', 'one'); z.writestr('two/file', 'two')
            with self.assertRaisesRegex(RuntimeError, 'layout'): installer.extract_zip(archive, root / 'output')


class MetadataTests(unittest.TestCase):
    def test_pinned_stable_revision_and_namespaces(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); metadata = root / 'sdk-macos'; metadata.mkdir()
            (metadata / 'repository2-3.xml').write_text('''<sdk:sdk-repository
                xmlns:sdk="http://schemas.android.com/sdk/android/repo/repository2/03"
                xmlns:generic="http://schemas.android.com/repository/android/generic/02"
                xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
                <license id="android-sdk-license" type="text">SDK terms</license>
                <remotePackage path="emulator"><type-details xsi:type="generic:genericDetailsType"/>
                  <revision><major>38</major></revision><archives><archive><complete><url>preview.zip</url><checksum>preview-sha</checksum></complete></archive></archives>
                </remotePackage>
                <remotePackage path="emulator"><type-details xsi:type="generic:genericDetailsType"/>
                  <revision><major>37</major><minor>2</minor><micro>12</micro></revision><display-name>Android Emulator</display-name>
                  <uses-license ref="android-sdk-license"/><archives><archive><complete><url>stable.zip</url><checksum>stable-sha</checksum></complete></archive></archives>
                </remotePackage></sdk:sdk-repository>''')
            lock = {'archives':[{'package':'emulator','name':'stable.zip','sha1':'stable-sha'}]}
            dest = root / 'sdk/emulator'; dest.mkdir(parents=True)
            installer.register_sdk_packages(installer.package_records(root, lock), {'emulator':dest})
            document = minidom.parse(str(dest / 'package.xml'))
            self.assertEqual(document.documentElement.namespaceURI, installer.COMMON_NAMESPACE)
            self.assertEqual(document.documentElement.getAttribute('xmlns:generic'), 'http://schemas.android.com/repository/android/generic/02')
            self.assertEqual(document.getElementsByTagName('major')[0].firstChild.data, '37')
            self.assertEqual(document.getElementsByTagName('localPackage')[0].getAttribute('path'), 'emulator')
            self.assertEqual(len(document.getElementsByTagName('archives')), 0)
    def test_pinned_archive_still_registers_after_the_catalog_moves_or_drops_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); metadata = root / 'sdk-macos'; metadata.mkdir()
            (metadata / 'repository2-3.xml').write_text('''<sdk:sdk-repository
                xmlns:sdk="http://schemas.android.com/sdk/android/repo/repository2/03"
                xmlns:generic="http://schemas.android.com/repository/android/generic/02"
                xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
                <license id="android-sdk-license" type="text">SDK terms</license>
                <remotePackage path="cmdline-tools;23.0"><type-details xsi:type="generic:genericDetailsType"/>
                  <revision><major>23</major></revision><display-name>Android SDK Command-line Tools</display-name>
                  <uses-license ref="android-sdk-license"/><archives><archive><complete><url>commandlinetools.zip</url><checksum>tools-sha</checksum></complete></archive></archives>
                </remotePackage></sdk:sdk-repository>''')
            moved = {'archives':[{'package':'cmdline-tools;latest','name':'commandlinetools.zip','sha1':'tools-sha'}]}
            dropped = {'archives':[{'package':'platform-tools','name':'platform-tools.zip','sha1':'tools-sha',
                                    'revision':'37.0.1','display_name':'Android SDK Platform-Tools'}]}
            moved_record = installer.package_records(root, moved)[0][2]
            dropped_record = installer.package_records(root, dropped)[0][2]
            self.assertEqual(moved_record.getAttribute('path'), 'cmdline-tools;23.0')
            self.assertEqual(dropped_record.getAttribute('path'), 'platform-tools')
            self.assertEqual(dropped_record.getElementsByTagName('major')[0].firstChild.data, '37')
            self.assertEqual(dropped_record.getElementsByTagName('micro')[0].firstChild.data, '1')
    def test_existing_binaries_allow_metadata_only_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); lock={'archives':[]}
            (root/'sdk/emulator').mkdir(parents=True); (root/'runtime/bin').mkdir(parents=True)
            (root/'sdk/emulator/emulator').touch(); (root/'runtime/bin/scrcpy').touch()
            fingerprint=hashlib.sha256(json.dumps(lock,sort_keys=True).encode()).hexdigest()
            (root/'installed-runtime.json').write_text(json.dumps({'fingerprint':fingerprint}))
            self.assertTrue(installer.runtime_installed(root,lock))
            self.assertFalse((root/'sdk/emulator/package.xml').exists())
    def test_accepted_license_is_not_prompted_again(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); sdk=root/'sdk'
            installer.accept_sdk_licenses({'android-sdk-license':'Terms'},sdk,root,accept=True)
            with patch('builtins.input',side_effect=AssertionError('Already accepted license prompted again')):
                installer.accept_sdk_licenses({'android-sdk-license':'Terms'},sdk,root)
    def test_module_update_keeps_sdk_fingerprint_but_image_change_invalidates_it(self):
        lock = {'android': 17, 'image_tag': 'default', 'archives': [
            {'package': 'system-images;android-37.0;default;arm64-v8a', 'sha256': 'a'},
            {'kind': 'microg_services', 'sha256': 'b'}]}
        first = installer.runtime_fingerprint(lock)
        lock['archives'][1]['sha256'] = 'c'
        self.assertEqual(installer.runtime_fingerprint(lock), first)
        lock['archives'][0]['sha256'] = 'd'
        self.assertNotEqual(installer.runtime_fingerprint(lock), first)
    def test_old_image_cleanup_keeps_userdata_and_refuses_redirected_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'runtime'; root.mkdir()
            images = root / 'sdk/system-images'
            old = [images / 'android-36/google_apis/arm64-v8a', images / 'android-36/default/arm64-v8a', images / 'android-36/default/x86_64']
            for image in old:
                image.mkdir(parents=True); (image / 'system.img').write_text('old image')
            current = images / 'android-37.0/default/arm64-v8a'
            current.mkdir(parents=True); (current / 'system.img').write_text('android 17')
            userdata = root / 'avd/MacAndroid_16_AOSP_arm64.avd/userdata-qemu.img'
            userdata.parent.mkdir(parents=True); userdata.write_text('user data')
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                installer.retire_old_images(root)
            self.assertFalse(any(image.exists() for image in old))                  # Android 16 and the Google APIs image are gone
            self.assertEqual((current / 'system.img').read_text(), 'android 17')   # the current runtime is untouched
            self.assertEqual(userdata.read_text(), 'user data')                     # so is the old data, kept as a backup
            self.assertIn('MacAndroid_16_AOSP_arm64.avd', printed.getvalue())
            with contextlib.redirect_stdout(io.StringIO()) as quiet:
                installer.retire_old_images(root)                                   # nothing left: harmless
            self.assertEqual(quiet.getvalue(), '')
            outside = Path(directory) / 'outside'; outside.mkdir()
            (outside / 'important').write_text('keep')
            old[0].symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, 'redirected'):
                installer.retire_old_images(root)
            self.assertEqual((outside / 'important').read_text(), 'keep')

    def test_installer_drops_a_stale_magisk_ramdisk_and_writes_the_config_in_one_step(self):
        source = MODULE.read_text()
        self.assertIn("config.get('android') != lock['android']", source)       # an Android 16 ramdisk must not outlive Android 16
        self.assertIn("pending.replace(config_path)", source)

if __name__ == '__main__': unittest.main()
