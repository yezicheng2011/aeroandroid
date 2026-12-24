#!/usr/bin/env python3
"""Install locked runtime archives, without downloading software on the Mac."""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
import xml.etree.ElementTree as ET
from xml.dom import minidom

PROJECT = Path(__file__).resolve().parents[1]
COMMON_NAMESPACE = 'http://schemas.android.com/repository/android/common/02'


def arm_translation_wanted(lock, graphics_only):
    """Intel Macs get ARM translation with the full (rooted) edition, unless AEROANDROID_ARM_TRANSLATION=0."""
    return lock.get('arch') == 'x86_64' and not graphics_only and os.environ.get('AEROANDROID_ARM_TRANSLATION', '1') != '0'


def selected_archives(lock, graphics_only=True):
    """Select the same archives for downloading, verification and extraction.

    The default AOSP install must work with a fresh cache that has never
    contained the optional GPL extensions or their provisioning dependencies.
    """
    return [entry for entry in lock['archives']
            if not (graphics_only and entry.get('relative_path', '').startswith('provision/'))
            and not (entry.get('kind') == 'arm_translation' and not arm_translation_wanted(lock, graphics_only))]


def package_destination(sdk, package):
    """Where an SDK package lives: platforms;android-36 -> platforms/android-36, and so on."""
    fixed = {'cmdline-tools;latest': 'cmdline-tools/latest', 'platform-tools': 'platform-tools', 'emulator': 'emulator'}
    return sdk / fixed.get(package, package.replace(';', '/'))


def archive_matches(package, entry):
    for complete in package.getElementsByTagName('complete'):
        urls = complete.getElementsByTagName('url')
        checksums = complete.getElementsByTagName('checksum')
        url = ''.join(n.data for n in urls[0].childNodes if n.nodeType == n.TEXT_NODE).strip() if urls else ''
        checksum = ''.join(n.data for n in checksums[0].childNodes if n.nodeType == n.TEXT_NODE).strip() if checksums else ''
        if Path(url).name == entry['name'] and checksum == entry['sha1']:
            return True
    return False


def synthetic_locked_package(document, entry):
    """Describe a pinned archive that Google's current catalog no longer lists.

    The zip itself is still checked by SHA-256 before extraction. package.xml only
    needs a local record so sdkmanager and avdmanager can see the installed files.
    """
    root = document.documentElement
    if not root.hasAttribute('xmlns:generic'):
        root.setAttribute('xmlns:generic', 'http://schemas.android.com/repository/android/generic/02')
    if not root.hasAttribute('xmlns:xsi'):
        root.setAttribute('xmlns:xsi', 'http://www.w3.org/2001/XMLSchema-instance')
    package = document.createElement('remotePackage')
    package.setAttribute('path', entry['package'])
    details = document.createElement('type-details')
    details.setAttribute('xsi:type', 'generic:genericDetailsType')
    package.appendChild(details)
    revision = document.createElement('revision')
    parts = str(entry.get('revision', '1')).split('.')
    for tag, value in zip(('major', 'minor', 'micro'), parts):
        node = document.createElement(tag)
        node.appendChild(document.createTextNode(value))
        revision.appendChild(node)
    package.appendChild(revision)
    display = document.createElement('display-name')
    display.appendChild(document.createTextNode(entry.get('display_name', entry['package'])))
    package.appendChild(display)
    license_ref = document.createElement('uses-license')
    license_ref.setAttribute('ref', 'android-sdk-license')
    package.appendChild(license_ref)
    return package


def package_records(cache, lock):
    """Select the exact repository revision whose archive bytes are locked.

    A package path can appear more than once (stable and preview). Keeping the
    original DOM also preserves namespace prefixes used inside xsi:type values.
    Google later moves a pinned archive to a versioned path, or drops it from the
    current index while the zip URL still serves the same bytes. The lock stays
    authoritative: match the archive name and SHA-1 anywhere in the catalog, and
    if the catalog no longer lists it, register the verified archive directly.
    """
    documents = {}
    records = []
    for entry in lock['archives']:
        if not entry.get('package'): continue
        catalog = 'images2-3.xml' if entry['package'].startswith('system-images;') else 'repository2-3.xml'
        if catalog not in documents:
            documents[catalog] = minidom.parse(str(cache / 'sdk-macos' / catalog))
        document = documents[catalog]
        selected = None
        fallback = None
        for package in document.getElementsByTagName('remotePackage'):
            if not archive_matches(package, entry):
                continue
            if package.getAttribute('path') == entry['package']:
                selected = package
                break
            if fallback is None:
                fallback = package
        if selected is None:
            selected = fallback if fallback is not None else synthetic_locked_package(document, entry)
        records.append((entry, document, selected))
    return records


def register_sdk_packages(records, destinations):
    """Raw Google ZIPs omit the local package.xml normally written by sdkmanager."""
    licenses = {}
    for entry, catalog, remote in records:
        document = minidom.Document()
        repository = document.createElementNS(COMMON_NAMESPACE, 'common:repository')
        document.appendChild(repository)
        for attribute in catalog.documentElement.attributes.values():
            if attribute.name == 'xmlns' or attribute.name.startswith('xmlns:'):
                repository.setAttribute(attribute.name, attribute.value)
        repository.setAttribute('xmlns:common', COMMON_NAMESPACE)
        local = document.createElement('localPackage')
        local.setAttribute('path', entry['package'])
        local.setAttribute('obsolete', 'false')
        for child in remote.childNodes:
            if child.nodeType == child.ELEMENT_NODE and child.tagName in ('type-details', 'revision', 'display-name', 'uses-license', 'dependencies'):
                local.appendChild(document.importNode(child, True))
        for reference in local.getElementsByTagName('uses-license'):
            license_id = reference.getAttribute('ref')
            node = next((n for n in catalog.getElementsByTagName('license') if n.getAttribute('id') == license_id), None)
            if node is None: raise RuntimeError('Missing SDK license in offline metadata: ' + license_id)
            repository.appendChild(document.importNode(node, True))
            text = ''.join(n.data for n in node.childNodes if n.nodeType in (n.TEXT_NODE, n.CDATA_SECTION_NODE)).strip()
            licenses[license_id] = text
        repository.appendChild(local)
        destination = destinations[entry['package']]
        if not destination.is_dir(): raise RuntimeError('SDK package directory is missing: ' + str(destination))
        pending = destination / 'package.xml.pending'
        pending.write_bytes(document.toxml(encoding='UTF-8'))
        pending.replace(destination / 'package.xml')
        print('Registered SDK package:', entry['package'], flush=True)
    return licenses


def accept_sdk_licenses(licenses, sdk, root, accept=False):
    (sdk / 'licenses').mkdir(parents=True, exist_ok=True)
    for license_id, text in licenses.items():
        digest = hashlib.sha1(text.encode()).hexdigest()
        target = sdk / 'licenses' / license_id
        previous = target.read_text().splitlines() if target.exists() else []
        if digest in previous: continue
        saved = root / (license_id + '.txt')
        saved.write_text(text + '\n')
        if not accept:
            print('\nSDK license saved to:', saved)
            print(text)
            if input('\nAfter reading, accept this SDK license? Type YES to continue: ').strip() != 'YES':
                raise RuntimeError('SDK license was not accepted; installation cancelled')
        target.write_text('\n'.join(previous + [digest]) + '\n')


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''): h.update(block)
    return h.hexdigest()


def extract_zip(source, destination):
    """SDK archives contain a top directory. Replace it with the package destination."""
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source) as z:
        tops = {Path(e.filename).parts[0] for e in z.infolist() if Path(e.filename).parts}
        if len(tops) != 1: raise RuntimeError(f'Unexpected SDK archive layout: {source.name}')
        for entry in z.infolist():
            parts = Path(entry.filename).parts[1:]
            if not parts: continue
            if '..' in parts or entry.filename.startswith('/'):
                raise RuntimeError('Unsafe ZIP path')
            target = destination.joinpath(*parts)
            mode = entry.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise RuntimeError('Unexpected symlink in SDK archive')
            if entry.is_dir(): target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(entry) as f, target.open('wb') as out: shutil.copyfileobj(f, out, 4 * 1024 * 1024)
                if mode: target.chmod(mode & 0o777)


def _inside(root, path):
    """True if `path` (already resolved) is `root` or below it."""
    return path == root or path.startswith(root + os.sep)


def _checked_tar_member(member, root):
    """Validate one member like tarfile's 'data' filter and return a sanitized copy.

    Used on Pythons without extraction filters (macOS's /usr/bin/python3 is 3.9.6).
    Rejects absolute paths, '..' components, device files and links that leave `root`.
    """
    name = member.name
    parts = name.split('/')
    if name.startswith('/') or os.path.isabs(name) or '..' in parts:
        raise RuntimeError(f'Unsafe path in archive: {name!r}')
    target = os.path.realpath(os.path.join(root, name))
    if not _inside(root, target):
        raise RuntimeError(f'Archive member escapes the destination: {name!r}')
    if member.ischr() or member.isblk() or member.isfifo() or member.isdev():
        raise RuntimeError(f'Device or special file in archive: {name!r}')
    if member.issym():
        link = member.linkname
        if link.startswith('/') or os.path.isabs(link):
            raise RuntimeError(f'Absolute symlink in archive: {name!r} -> {link!r}')
        resolved = os.path.realpath(os.path.join(os.path.dirname(os.path.join(root, name)), link))
        if not _inside(root, resolved):
            raise RuntimeError(f'Symlink escapes the destination: {name!r} -> {link!r}')
    elif member.islnk():
        link = member.linkname
        if link.startswith('/') or os.path.isabs(link) or '..' in link.split('/'):
            raise RuntimeError(f'Unsafe hard link in archive: {name!r} -> {link!r}')
        if not _inside(root, os.path.realpath(os.path.join(root, link))):
            raise RuntimeError(f'Hard link escapes the destination: {name!r} -> {link!r}')
    elif not (member.isreg() or member.isdir()):
        raise RuntimeError(f'Unsupported archive member type: {name!r}')
    member = copy.copy(member)
    # Same permission policy as the 'data' filter: no setuid/setgid/sticky, no group/other
    # write; files keep their executable bits only if the owner may execute them.
    mode = member.mode & 0o755
    if member.isreg() or member.islnk():
        if not mode & 0o100: mode &= ~0o111
        mode |= 0o600
    elif member.isdir():
        mode |= 0o700
    member.mode = mode
    member.uid = member.gid = 0
    member.uname = member.gname = ''
    return member


def _extract_tar_checked(archive, destination):
    root = os.path.realpath(str(destination))
    directories = []
    for member in archive:
        checked = _checked_tar_member(member, root)
        target = os.path.join(root, checked.name)
        # A retry re-extracts over an earlier partial install. Replace what is already there
        # instead of writing through an existing link (or failing on an existing hard link).
        if not checked.isdir() and (os.path.islink(target) or os.path.isfile(target)): os.unlink(target)
        if checked.isdir(): directories.append(checked)
        archive.extract(checked, root, set_attrs=not checked.isdir())
    for directory in sorted(directories, key=lambda m: m.name, reverse=True):
        path = os.path.join(root, directory.name)
        if os.path.isdir(path) and not os.path.islink(path): os.chmod(path, directory.mode)


def extract_tar(source, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(source) as t:
        if hasattr(tarfile, 'data_filter'):
            t.extractall(destination, filter='data')
        else:
            # Python before 3.12 (and its 3.8-3.11 security backports): macOS ships 3.9.6.
            _extract_tar_checked(t, destination)


def runtime_fingerprint(lock):
    core = {key: value for key, value in lock.items() if key != 'archives'}
    core['archives'] = [entry for entry in lock['archives'] if entry.get('package') or entry.get('kind') in ('python', 'jdk', 'scrcpy')]
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()


def runtime_installed(root, lock):
    marker = root / 'installed-runtime.json'
    # A marker that is missing, or was cut short by a crash or a full disk, means "install again".
    # Failing on it would stop every later install until someone found and deleted the file.
    try: previous = json.loads(marker.read_text())
    except (OSError, ValueError): previous = {}
    if not isinstance(previous, dict): previous = {}
    fingerprint = runtime_fingerprint(lock)
    return (previous.get('fingerprint') == fingerprint and
            (root / 'sdk/emulator/emulator').exists() and (root / 'runtime/bin/scrcpy').exists())


# System images of runtimes this app no longer uses: the old Google APIs image and Android 16 (android-36).
OLD_IMAGES = ('google_apis/arm64-v8a', 'default/arm64-v8a', 'default/x86_64')


def retire_old_images(root):
    """Remove only our obsolete SDK images after the current runtime is provisioned.

    The AVDs built from them keep their apps and data as an offline backup.
    Never follow a redirected SDK path outside this private installation.
    """
    root = root.resolve()
    removed = False
    for leaf in OLD_IMAGES:
        image = root / 'sdk/system-images/android-36' / leaf
        if not image.exists() and not image.is_symlink():
            continue
        if image.is_symlink() or not image.resolve().is_relative_to(root):
            raise RuntimeError('Old SDK image path is redirected; refusing cleanup')
        shutil.rmtree(image)
        removed = True
    if removed:
        backups = sorted(p.name for p in (root / 'avd').glob('MacAndroid_*.avd') if not p.name.startswith('MacAndroid_17_'))
        print('Removed the old Android system images (Android 16 and the Google APIs image).')
        if backups:
            print(f'Your previous apps and data are kept as a backup in {root / "avd"}: {", ".join(backups)}. '
                  'Delete them to free disk space once you no longer need them.')


def install(cache, root, lock, accept_licenses=False, build=True, graphics_only=True, prime_snapshot=False):
    sdk = root / 'sdk'
    runtime = root / 'runtime'
    root.mkdir(parents=True, exist_ok=True)
    # Every path and digest is fixed in the shipped lockfile, not inferred from filenames.
    archives = selected_archives(lock, graphics_only)
    selected_lock = {**lock, 'archives': archives}
    for entry in archives:
        archive = cache / entry['relative_path']
        if not archive.is_file(): raise RuntimeError(f'Missing runtime archive: {archive}')
        print('Checking:', archive.name, flush=True)
        if sha256(archive) != entry['sha256']: raise RuntimeError(f'Checksum mismatch: {archive.name}')
    metadata = ET.parse(cache / 'sdk-macos/repository2-3.xml').getroot()
    license_node = next(x for x in metadata.findall('license') if x.get('id') == 'android-sdk-license')
    license_text = license_node.text.strip()
    license_file = root / 'ANDROID-SDK-LICENSE.txt'
    license_file.write_text(license_text + '\n')
    accepted = sdk / 'licenses/android-sdk-license'
    license_digest = hashlib.sha1(license_text.encode()).hexdigest()
    previously_accepted = accepted.exists() and license_digest in accepted.read_text().splitlines()
    if not accept_licenses and not previously_accepted:
        print('\nAndroid SDK license saved to:', license_file)
        print(license_text)
        if input('\nAfter reading, accept this SDK license? Type YES to continue: ').strip() != 'YES':
            raise RuntimeError('SDK license was not accepted; installation cancelled')
    (sdk / 'licenses').mkdir(parents=True, exist_ok=True)
    if not previously_accepted: accepted.write_text(license_digest + '\n')
    destinations = {e['package']: package_destination(sdk, e['package']) for e in archives if e.get('package')}
    marker = root / 'installed-runtime.json'
    fingerprint = runtime_fingerprint(lock)
    already = runtime_installed(root, lock)
    if not already:
        # Do not overwrite a running VM's dependencies.
        controller = PROJECT / 'backend/subsystem.py'
        check = subprocess.run([sys.executable, str(controller), 'status', '--root', str(root)], capture_output=True, text=True)
        status = json.loads(check.stdout)
        if status.get('data', {}).get('state') in ['running', 'booting'] or status.get('data', {}).get('runtime_process_active'):
            raise RuntimeError('Stop the existing Android subsystem before installing runtime dependencies')
        for entry in archives:
            archive = cache / entry['relative_path']
            print('Installing:', archive.name, flush=True)
            if entry.get('package'):
                extract_zip(archive, destinations[entry['package']])
            elif entry['kind'] == 'python':
                # Install.command has already bootstrapped this exact Python.
                if not (runtime / 'python/bin/python3').exists(): extract_tar(archive, runtime)
            elif entry['kind'] == 'jdk': extract_tar(archive, runtime / 'java')
            elif entry['kind'] == 'scrcpy': extract_tar(archive, runtime / 'scrcpy')
        (runtime / 'bin').mkdir(parents=True, exist_ok=True)
        scrcpy = next(p for p in (runtime / 'scrcpy').rglob('scrcpy') if p.is_file())
        link = runtime / 'bin/scrcpy'
        link.unlink(missing_ok=True); link.symlink_to(scrcpy)
    # Repair the installation record even when the previous binary-install marker
    # matches. Existing users keep their SDK files, AVDs, applications and userdata.
    licenses = register_sdk_packages(package_records(cache, selected_lock), destinations)
    accept_sdk_licenses(licenses, sdk, root, accept_licenses)
    pending = marker.with_name(marker.name + '.pending')   # replace in one step, like config.json below
    pending.write_text(json.dumps({'fingerprint': fingerprint}, indent=2))
    pending.replace(marker)
    java_home = next((runtime / 'java').glob('*/Contents/Home'))
    config_path = root / 'config.json'
    config = json.loads(config_path.read_text()) if config_path.exists() else {}
    if graphics_only or config.get('image_tag') != 'default' or config.get('android') != lock['android']:
        # AOSP-only installs must not keep booting an earlier rooted ramdisk.
        # An override patched for a different system image is stale as well.
        config.pop('magisk_ramdisk', None)
    config.update({'android': lock['android'], 'image_tag': 'default', 'sdk': str(sdk), 'java_home': str(java_home)})
    pending = config_path.with_name('config.json.pending')   # replace in one step: a crash must not leave a torn file
    pending.write_text(json.dumps(config, indent=2))
    pending.chmod(0o600)
    pending.replace(config_path)
    env = {**os.environ, 'JAVA_HOME': str(java_home), 'ANDROID_SUBSYSTEM_SDK': str(sdk),
           'ANDROID_SUBSYSTEM_HOME': str(root), 'PYTHON': sys.executable,
           'PATH': str(runtime / 'python/bin') + ':' + str(runtime / 'bin') + ':' + str(java_home / 'bin') + ':' + os.environ.get('PATH', '')}
    subprocess.run([sys.executable, str(PROJECT / 'backend/subsystem.py'), 'create'], env=env, check=True)
    # Full provisioning adds persistent Magisk root to this private runtime.
    if build:
        subprocess.run(['/bin/bash', str(PROJECT / 'scripts/build-mac.sh')], env=env, check=True)
        if not graphics_only:
            subprocess.run([sys.executable, str(PROJECT / 'scripts/provision-mac.py'), str(cache)], env=env, check=True)
            subprocess.run([sys.executable, str(PROJECT / 'scripts/provision-microg.py'), str(cache)], env=env, check=True)
            if arm_translation_wanted(lock, graphics_only):
                # Optional extra: a failure here must not undo an otherwise good install.
                translated = subprocess.run([sys.executable, str(PROJECT / 'scripts/provision-arm-translation.py'), str(cache)], env=env)
                if translated.returncode:
                    print('Intel Mac: ARM translation was not installed; apps with only arm64 code will not run. '
                          'Retry: python3 scripts/provision-arm-translation.py runtime-cache')
            subprocess.run([sys.executable, str(PROJECT / 'scripts/preinstall-apps.py'), str(cache)], env=env, check=True)
            retire_old_images(root)
        # Save a Quick Boot snapshot now so the first app you open starts in seconds. Only a speed-up.
        primed = subprocess.run([sys.executable, str(PROJECT / 'backend/subsystem.py'), 'prime'], env=env)
        if primed.returncode: print('Quick Boot snapshot was not saved; the first launch will be slower.')
        app_folder = Path.home() / 'Applications'
        app_folder.mkdir(exist_ok=True)
        built = PROJECT / 'dist/Android Subsystem.app'
        target = app_folder / built.name
        if target.exists():
            print('An install already exists. Quit the manager app before updating.')
            backup = app_folder / 'Android Subsystem.previous.app'
            if backup.exists(): shutil.rmtree(backup)
            target.rename(backup)
        shutil.copytree(built, target, symlinks=True)
        subprocess.run(['/usr/bin/open', str(target)], check=True)
        print('Install complete:', target)
    elif prime_snapshot:
        # The Mac app is already installed (the .pkg or an existing build). Still save a
        # Quick Boot snapshot so the first Android app opens quickly. Failure is not fatal.
        print('Saving Quick Boot snapshot…', flush=True)
        primed = subprocess.run([sys.executable, str(PROJECT / 'backend/subsystem.py'), 'prime'], env=env)
        if primed.returncode:
            print('Quick Boot snapshot was not saved; the first launch will be slower.')
        print('Android runtime install complete.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('cache', type=Path)
    parser.add_argument('--root', type=Path, default=Path.home() / 'Library/Application Support/AndroidSubsystem')
    parser.add_argument('--accept-sdk-license', action='store_true')
    edition = parser.add_mutually_exclusive_group()
    edition.add_argument('--graphics-only', action='store_true', default=True,
                         help='Install AOSP without optional GPL extensions (default)')
    edition.add_argument('--with-gpl', dest='graphics_only', action='store_false',
                         help='Opt into Magisk, microG and pre-installed apps, including GPL extensions')
    parser.add_argument('--runtime-only', action='store_true',
                        help='Install the Android runtime for an app that is already built. Do not rebuild the Mac app.')
    args = parser.parse_args()
    if platform.system() != 'Darwin': raise RuntimeError('Requires a Mac')
    lock = json.loads(Path(os.environ.get('ANDROID_SUBSYSTEM_LOCK') or PROJECT / 'scripts/runtime-lock.json').read_text())
    # A retry with existing dependencies needs space for compilation, not another
    # full SDK extraction. Full provisioning also needs room for Guest userdata.
    required_gb = (2 if args.graphics_only else 12) if runtime_installed(args.root, lock) else 20
    if arm_translation_wanted(lock, args.graphics_only): required_gb += 8   # Google's image (2 GB) and a 5.5 GB working copy
    if shutil.disk_usage(args.root.parent if args.root.parent.exists() else Path.home()).free < required_gb * 1024**3:
        raise RuntimeError(f'At least {required_gb} GB free disk space is required for this installation stage')
    if not args.runtime_only:
        subprocess.run(['/usr/bin/xcrun', '--find', 'swift'], check=True, stdout=subprocess.DEVNULL)
    install(args.cache.resolve(), args.root.resolve(), lock, args.accept_sdk_license,
            build=not args.runtime_only, graphics_only=args.graphics_only, prime_snapshot=args.runtime_only)


if __name__ == '__main__':
    try: main()
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError, StopIteration) as e:
        print('Install did not finish:', e, file=sys.stderr); sys.exit(1)
