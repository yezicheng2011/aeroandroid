#!/usr/bin/env python3
"""Local Android subsystem controller. No HTTP listener; one JSON response per call."""
from __future__ import annotations

import argparse
import base64
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import re
import shutil
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid

PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+\Z")
WIDGET_CLASS = re.compile(r"\.?[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*\Z")
COMPANION = "dev.dan.androidsubsystem"
AUTHORITY = COMPANION + ".bridge"
DEFAULTS = {"android": 17, "image_tag": "default", "port": 5580, "memory_mb": 4096, "memory_mode": "auto",
            "memory_min_mb": 2048, "memory_max_mb": 8192, "cores": 4,
            "resolution": "1280x960/200", "fps": 60, "bitrate": "12M", "gpu": "auto"}
RETIRED_ANDROID = (16,)   # no longer offered; a saved config that still names one is upgraded by migrate_legacy()


class SubsystemError(Exception):
    """An error with an English message. `code`, when set, lets the Mac app show its own translation."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def host_arch():
    """'arm64' on Apple Silicon (also in a Rosetta shell), 'x86_64' on an Intel Mac."""
    if platform.machine() == "arm64":
        return "arm64"
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-in", "hw.optional.arm64"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    return "arm64" if out.strip() == "1" else "x86_64"


def host_memory():
    """Physical and reclaimable host RAM in MiB, or None if macOS metrics are unavailable.

    vm_stat's purgeable pages overlap other page counts, so they are not added.
    This is a conservative boot-time estimate, not a live VM balloon interface.
    """
    if platform.system() != "Darwin":
        return None
    try:
        total = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"],
                               capture_output=True, text=True, timeout=5, check=True).stdout
        stats = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True,
                               timeout=5, check=True).stdout
        page = re.search(r"page size of ([0-9]+) bytes", stats)
        counts = [re.search(r"^Pages " + name + r":\s+([0-9]+)\.", stats, re.MULTILINE)
                  for name in ("free", "inactive", "speculative")]
        if not page or not all(counts):
            return None
        total_mb = int(total.strip()) // (1024 * 1024)
        available_mb = sum(int(count[1]) for count in counts) * int(page[1]) // (1024 * 1024)
        if total_mb <= 0 or int(page[1]) not in (4096, 16384):
            return None
        return {"total_mb": total_mb, "available_mb": min(total_mb, available_mb)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def env_int(name, default):
    """A positive whole number from the environment, or `default` when it is unset or not one."""
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def atomic_json(path: Path, value):
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except (ValueError, OSError) as e:
        raise SubsystemError(f"Cannot read {path}: {e}") from e


def package_name(value):
    if not isinstance(value, str) or not PACKAGE.fullmatch(value):
        raise SubsystemError("Invalid Android package name")
    return value


def widget_provider(value):
    """A flattened Android component, canonicalized for short/full class comparisons."""
    if not isinstance(value, str) or len(value) > 512 or value.count("/") != 1:
        raise SubsystemError("Invalid Android widget provider")
    package, activity = value.split("/")
    if not PACKAGE.fullmatch(package) or not WIDGET_CLASS.fullmatch(activity):
        raise SubsystemError("Invalid Android widget provider")
    return package + "/" + (package + activity if activity.startswith(".") else activity)


def widget_id(value):
    if type(value) is not int or not 1 <= value <= 2147483647:
        raise SubsystemError("Widget ID must be a positive whole number")
    return value


def widget_size(width, height):
    if any(type(value) is not int or not 64 <= value <= 1280 for value in (width, height)):
        raise SubsystemError("Widget width and height must be whole numbers between 64 and 1280 dp")
    return width, height


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def icns_from_png(png):
    """Wrap one 512x512 PNG as a macOS .icns (type ic09); Finder and the Dock scale it."""
    if not png.startswith(PNG_MAGIC) or len(png) < 33 or int.from_bytes(png[16:24], "big") != (512 << 32 | 512):
        raise SubsystemError("The app icon must be a 512x512 PNG")
    entry = b"ic09" + (len(png) + 8).to_bytes(4, "big") + png
    return b"icns" + (len(entry) + 8).to_bytes(4, "big") + entry


def image_folder(android):
    """SDK folder name of the system image for an Android version; Android 17 is published as android-37.0."""
    return "37.0" if android == 17 else str(android + 20)


def read_plist(path):
    """A property list as a dict, or {} when it is missing or unreadable."""
    try:
        return plistlib.loads(Path(path).read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        return {}


def shared_path(value):
    """Restrict guest file operations to the designated exchange directory."""
    if not isinstance(value, str) or not value.startswith("/sdcard/Download/MacBridge/"):
        raise SubsystemError("Guest files must be inside /sdcard/Download/MacBridge/")
    if any(x in value for x in ("\n", "\r", "\x00")) or ".." in PurePosixPath(value).parts:
        raise SubsystemError("Invalid shared file path")
    if not re.fullmatch(r"[/A-Za-z0-9._ -]+", value):
        raise SubsystemError("Unsupported characters in shared file name")
    return value


class Controller:
    def __init__(self, root=None, runner=None):
        default = Path.home() / "Library/Application Support/AndroidSubsystem"
        self.root = Path(root or os.environ.get("ANDROID_SUBSYSTEM_HOME", default)).expanduser()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.logs = self.root / "logs"
        self.logs.mkdir(exist_ok=True)
        self.runner = runner or subprocess.run
        self.arch = host_arch()   # which system image and emulator build this Mac runs
        # A cold boot can be slow on an older Intel Mac, so the wait is adjustable.
        self.boot_timeout = env_int("ANDROID_SUBSYSTEM_BOOT_TIMEOUT", 240 if self.arch == "arm64" else 480)
        # Quick Boot snapshots are for everyday use only. Provisioning builds a Controller
        # directly and always cold boots, because Magisk modules apply at boot.
        self.quick_boot = False
        self.children = {}
        self._avd_checked = False
        self._guest_prepared = None
        saved = read_json(self.root / "config.json", {})
        self.config = self.loaded_config(saved)
        self.validate_config(self.config)
        self.sdk = Path(os.environ.get("ANDROID_SUBSYSTEM_SDK",
                        self.config.get("sdk", str(Path.home() / "Library/Android/sdk")))).expanduser()
        self.avd_home = self.root / "avd"
        self.avd_home.mkdir(exist_ok=True)
        runtime = self.root / "runtime"
        java_home = self.config.get("java_home", os.environ.get("JAVA_HOME", ""))
        path = [str(runtime / "bin"), str(Path(java_home) / "bin") if java_home else "", str(self.sdk / "platform-tools"),
                "/opt/homebrew/bin", "/usr/local/bin", os.environ.get("PATH", "")]
        self.env = {**os.environ, "ANDROID_HOME": str(self.sdk),
                    "ANDROID_SDK_ROOT": str(self.sdk), "ANDROID_AVD_HOME": str(self.avd_home),
                    "PATH": os.pathsep.join(p for p in path if p)}   # an empty entry would put the current folder on PATH
        if java_home:
            self.env["JAVA_HOME"] = java_home

    @staticmethod
    def validate_config(c):
        if c.get("android") not in (DEFAULTS["android"], *RETIRED_ANDROID):   # a retired one still loads, to be upgraded
            raise SubsystemError(f"Only Android {DEFAULTS['android']} is supported")
        if c.get("image_tag", "default") not in ("default", "google_apis"):
            raise SubsystemError("Unknown Android system image type")
        if type(c.get("port")) is not int or c["port"] % 2 or not 5554 <= c["port"] <= 5680:
            raise SubsystemError("Emulator port must be even, between 5554 and 5680")
        for k, low, high in [("memory_mb", 2048, 16384), ("memory_min_mb", 2048, 16384),
                             ("memory_max_mb", 2048, 16384), ("cores", 2, 12), ("fps", 15, 120)]:
            if type(c.get(k)) is not int or not low <= c[k] <= high:
                raise SubsystemError(f"Invalid {k}: expected {low}..{high}")
        if c.get("memory_mode") not in ("auto", "manual"):
            raise SubsystemError("Memory mode must be auto or manual")
        if c["memory_min_mb"] > c["memory_max_mb"]:
            raise SubsystemError("Minimum memory cannot exceed maximum memory")
        if c["memory_min_mb"] % 256 or c["memory_max_mb"] % 256:
            raise SubsystemError("Automatic memory limits must be multiples of 256 MiB")
        if not re.fullmatch(r"[0-9]{3,4}x[0-9]{3,4}/[0-9]{2,3}", str(c.get("resolution"))):
            raise SubsystemError("Resolution must be WIDTHxHEIGHT/DPI")
        w, h, dpi = map(int, re.split(r"[x/]", c["resolution"]))
        if not (320 <= w <= 3840 and 320 <= h <= 3840 and 100 <= dpi <= 640):
            raise SubsystemError("Resolution or DPI outside supported range")
        if c.get("gpu") not in ("auto", "host"):
            raise SubsystemError("GPU mode must be auto or host")
        if not re.fullmatch(r"[1-9][0-9]?M", str(c.get("bitrate"))):
            raise SubsystemError("Invalid video bitrate")

    @property
    def api(self):
        return self.config["android"] + 20

    @property
    def image_api(self):
        return image_folder(self.config["android"])

    @property
    def outdated(self):
        """True for an install from before the current runtime: the old Google image, or the retired Android 16."""
        return self.image_tag != "default" or self.config["android"] != DEFAULTS["android"]

    def migrate_legacy(self):
        """Move an outdated install onto the current runtime (Android 17, AOSP image).

        Such an install is the old Google-image setup (a config without `image_tag`) or the retired Android 16.
        Its device and data stay untouched as a backup: the current runtime uses its own device. This switches
        to Android 17 once the installer has put its image in the SDK, or says plainly that the installer has
        to run first."""
        if self.running_emulator() or self.unconfirmed_shutdown():
            raise SubsystemError("The old Android is still running. Stop it, then start again.", code="shutdown_unconfirmed")
        android = DEFAULTS["android"]
        if (self.sdk / f"system-images/android-{image_folder(android)}/default/{self.abi}/system.img").is_file():
            config = {**self.config, "android": android, "image_tag": "default"}
            config.pop("magisk_ramdisk", None)   # it was patched from the old image
            atomic_json(self.root / "config.json", config)
            self.config = config
            return
        raise SubsystemError(f"This Mac still has an older Android setup, and Android {android} is not installed yet. "
                             "Open Android Subsystem and install Android from the app. "
                             "Your old apps and data are kept as a backup.", code="runtime_upgrade_needed")

    def loaded_config(self, saved):
        if not isinstance(saved, dict):
            raise SubsystemError(f"Cannot read {self.root / 'config.json'}: expected a JSON object")
        config = {**DEFAULTS, **saved}
        # A previous explicit RAM choice is preserved until the user selects Automatic.
        if "memory_mb" in saved and "memory_mode" not in saved:
            config["memory_mode"] = "manual"
        # Existing installations must remain identifiable so they can be stopped
        # safely before migration. New installations always select AOSP.
        if "image_tag" not in saved and saved and (self.root / "avd" / f"MacAndroid_{config['android']}_arm64.ini").exists():
            config["image_tag"] = "google_apis"
        return config

    @property
    def image_tag(self):
        return self.config["image_tag"]

    @property
    def magisk_image_dir(self):
        base = self.root / "images" / str(self.config["android"])
        return base / "default" if self.image_tag == "default" else base

    @property
    def abi(self):
        return "arm64-v8a" if self.arch == "arm64" else "x86_64"

    @property
    def avd(self):
        tag = "arm64" if self.arch == "arm64" else "x86_64"
        if self.image_tag == "default":
            return f"MacAndroid_{self.config['android']}_AOSP_{tag}"
        return f"MacAndroid_{self.config['android']}_{tag}"

    @property
    def serial(self):
        return f"emulator-{self.config['port']}"

    def tool(self, name):
        paths = {"adb": self.sdk / "platform-tools/adb",
                 "emulator": self.sdk / "emulator/emulator",
                 "sdkmanager": self.sdk / "cmdline-tools/latest/bin/sdkmanager",
                 "avdmanager": self.sdk / "cmdline-tools/latest/bin/avdmanager"}
        candidate = paths.get(name)
        if candidate and candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        found = shutil.which(name, path=self.env["PATH"])
        if found:
            return found
        if name in ("sdkmanager", "avdmanager"):
            for prefix in [Path("/opt/homebrew"), Path("/usr/local")]:
                p = prefix / f"share/android-commandlinetools/cmdline-tools/latest/bin/{name}"
                if p.is_file():
                    return str(p)
        raise SubsystemError(f"Missing {name}. Open Android Subsystem and install Android from the app.")

    def run(self, argv, timeout=30, check=True, input=None):
        try:
            r = self.runner(argv, text=True, input=input, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout, env=self.env)
        except subprocess.TimeoutExpired as e:
            raise SubsystemError(f"Command timed out after {timeout}s: {Path(argv[0]).name}") from e
        except OSError as e:
            raise SubsystemError(str(e)) from e
        if check and r.returncode:
            raise SubsystemError((r.stderr or r.stdout or f"Exit {r.returncode}").strip()[-4000:])
        return r

    def adb(self, *args, timeout=30, check=True):
        if args and args[0] == "shell":
            args = ("shell", shlex.join(args[1:]))
        return self.run([self.tool("adb"), "-s", self.serial, *args], timeout, check)

    @contextlib.contextmanager
    def locked(self):
        with (self.root / "controller.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            # Other CLI requests may have selected a different port while this
            # request was waiting for the controller lock.
            saved = read_json(self.root / "config.json", None)
            if saved is not None:
                self.config = self.loaded_config(saved)
                self.validate_config(self.config)
            yield

    @staticmethod
    def ports_available(port):
        probes = []
        try:
            for value in (port, port + 1):
                probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                probes.append(probe)
                # A recently closed console can leave TCP TIME_WAIT entries.
                # listen() still rejects a real listener after address reuse.
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(("127.0.0.1", value))
                probe.listen(1)
            return True
        except OSError:
            return False
        finally:
            for probe in probes:
                probe.close()

    def unconfirmed_shutdown(self):
        return bool(read_json(self.root / "emulator.json", {})) and not self.ports_available(self.config["port"])

    def select_start_port(self):
        current = self.config["port"]
        if self.ports_available(current):
            return
        if self.running_emulator() or self.device() or self.unconfirmed_shutdown():
            raise SubsystemError("The Android ports are still in use and the previous subsystem has not confirmed it exited. "
                                 "Stop the subsystem first, then change memory or start again.", code="shutdown_unconfirmed")
        # Do not stop or take control of a program occupying these ports.
        for port in range(5554, 5681, 2):
            if port != current and self.ports_available(port):
                candidate = {**self.config, "port": port}
                atomic_json(self.root / "config.json", candidate)
                self.config = candidate
                return
        raise SubsystemError("No free Android port pair (5554-5681). Close emulators you do not need and try again.", code="no_free_port")

    def configured(self):
        return (self.avd_home / f"{self.avd}.ini").exists()

    def device(self):
        r = self.adb("get-state", timeout=5, check=False)
        if r.returncode or r.stdout.strip() != "device":
            self._avd_checked = False
            return False
        if self._avd_checked:
            return True
        actual = self.adb("emu", "avd", "name", timeout=5, check=False).stdout.splitlines()
        if not actual or actual[0].strip() != self.avd:
            raise SubsystemError(f"Port {self.config['port']} belongs to another emulator; refusing to control it")
        self._avd_checked = True
        return True

    def ready(self):
        if not self.device():
            raise SubsystemError("Android subsystem is stopped; start it first")
        if self.adb("shell", "getprop", "sys.boot_completed", timeout=5).stdout.strip() != "1":
            raise SubsystemError("Android is still booting")
        api = self.adb("shell", "getprop", "ro.build.version.sdk").stdout.strip()
        if api != str(self.api):
            raise SubsystemError(f"Expected Android API {self.api}, got {api}")

    def prepare_guest(self):
        """Wake the headless display and apply the window settings once per emulator process."""
        record = read_json(self.root / "emulator.json", {})
        marker = record.get("birth") or record.get("pid")
        if marker and self._guest_prepared == marker:
            return
        # One adb shell instead of six: every app window used to pay for each round trip.
        self.adb("shell", "sh", "-c",
                 "input keyevent KEYCODE_WAKEUP; "
                 "wm dismiss-keyguard; "
                 "settings put global force_resizable_activities 1; "
                 "settings put global enable_freeform_support 1; "
                 "settings put global stay_on_while_plugged_in 3; "
                 "mkdir -p /sdcard/Download/MacBridge",
                 check=False)
        self._guest_prepared = marker

    def diagnostic(self):
        checks = []
        checks.append({"name": "Mac (Apple Silicon or Intel)", "ok": platform.system() == "Darwin",
                      "detail": f"{platform.platform()} · {self.arch}"})
        for name in ("adb", "emulator", "scrcpy", "sdkmanager", "avdmanager"):
            try:
                p = self.tool(name)
                checks.append({"name": name, "ok": True, "detail": p})
            except SubsystemError as e:
                checks.append({"name": name, "ok": False, "detail": str(e)})
        android = DEFAULTS["android"]   # the runtime this app runs, also when an older install still has to be upgraded
        image = self.sdk / f"system-images/android-{image_folder(android)}/default/{self.abi}/system.img"
        checks.append({"name": f"Android {android} {self.abi} image", "ok": image.exists(), "detail": str(image)})
        try:
            if self.device():   # which app CPU types Android runs: an Intel Mac needs ARM translation for arm64-only apps
                abis = self.adb("shell", "getprop", "ro.product.cpu.abilist", check=False).stdout.strip()
                checks.append({"name": "Android CPU types (apps)", "ok": bool(abis), "detail": abis or "unknown"})
        except SubsystemError:
            pass
        try:
            result = self.run([self.tool("emulator"), "-accel-check"], check=False)
            checks.append({"name": "Hardware acceleration", "ok": result.returncode == 0,
                          "detail": (result.stdout + result.stderr).strip()})
            help_text = self.run([self.tool("scrcpy"), "--help"]).stdout
            checks.append({"name": "Independent virtual displays", "ok": "--new-display" in help_text,
                          "detail": "scrcpy must support --new-display and --start-app"})
        except SubsystemError as e:
            checks.append({"name": "Runtime capability", "ok": False, "detail": str(e)})
        return {"checks": checks, "config": self.config, "root": str(self.root)}

    def configure(self, changes):
        allowed = set(DEFAULTS) | {"sdk", "java_home", "magisk_ramdisk"}
        if set(changes) - allowed:
            raise SubsystemError("Unknown configuration field")
        with self.locked():
            if self.running_emulator() or self.device() or self.unconfirmed_shutdown():
                raise SubsystemError("Stop Android before changing runtime settings")
            if self.outdated:
                self.migrate_legacy()
            candidate = {**self.config, **changes}
            # Existing CLI clients setting a size still request that exact size.
            if "memory_mb" in changes and "memory_mode" not in changes:
                candidate["memory_mode"] = "manual"
            if candidate["android"] != DEFAULTS["android"] or candidate["image_tag"] != "default":
                raise SubsystemError(f"Only Android {DEFAULTS['android']} (AOSP image) is supported")
            self.validate_config(candidate)
            for field in ("sdk", "java_home"):
                if field in candidate and not Path(candidate[field]).is_absolute():
                    raise SubsystemError(f"{field} path must be absolute")
            atomic_json(self.root / "config.json", candidate)
            self.config = candidate
            return {"config": candidate}

    def create(self):
        with self.locked():
            if self.outdated:
                self.migrate_legacy()
            if self.configured():
                return {"avd": self.avd, "created": False}
            image = self.sdk / f"system-images/android-{self.image_api}/{self.image_tag}/{self.abi}/system.img"
            if not image.is_file():
                raise SubsystemError(f"The Android {self.config['android']} image is missing. "
                                     "Open Android Subsystem and install Android from the app.")
            self.run([self.tool("avdmanager"), "--verbose", "create", "avd", "--name", self.avd,
                      "--package", f"system-images;android-{self.image_api};{self.image_tag};{self.abi}",
                      "--path", str(self.avd_home / f"{self.avd}.avd")], timeout=90, input="no\n")
            config_file = self.avd_home / f"{self.avd}.avd/config.ini"
            settings = dict(line.split("=", 1) for line in config_file.read_text().splitlines()
                            if "=" in line)
            settings.update({"hw.keyboard": "yes", "hw.gpu.enabled": "yes", "hw.gpu.mode": "auto",
                             "hw.ramSize": str(self.config["memory_mb"]), "hw.cpu.ncore": str(self.config["cores"]),
                             "disk.dataPartition.size": "8G", "hw.lcd.width": "1280", "hw.lcd.height": "960",
                             "hw.lcd.density": "200", "hw.audioInput": "yes", "hw.audioOutput": "yes"})
            config_file.write_text("\n".join(f"{k}={v}" for k, v in settings.items()) + "\n")
            return {"avd": self.avd, "created": True}

    def memory_budget(self):
        """Choose a guest RAM ceiling for the next boot, retaining memory for the Mac.

        Automatic mode targets at most half physical RAM and leaves at least 2 GiB
        (or a quarter of physical RAM) of currently reclaimable memory for macOS.
        The configured floor wins under pressure; missing metrics use that floor.
        Allocations are rounded down to 256 MiB and bounded by the chosen limits.
        """
        mode = self.config["memory_mode"]
        minimum, maximum = self.config["memory_min_mb"], self.config["memory_max_mb"]
        host = host_memory() if mode == "auto" else None
        if mode == "manual":
            selected, source = self.config["memory_mb"], "manual"
        elif host is None:
            selected, source = minimum, "fallback"
        else:
            reserve = max(2048, host["total_mb"] // 4)
            budget = min(host["total_mb"] // 2, host["available_mb"] - reserve)
            selected = max(minimum, min(maximum, budget // 256 * 256))
            source = "host"
        return {"mode": mode, "selected_mb": selected, "source": source,
                "min_mb": minimum, "max_mb": maximum,
                "host_total_mb": host["total_mb"] if host else None,
                "host_available_mb": host["available_mb"] if host else None}

    def memory_status(self, running=None):
        budget = self.memory_budget()
        if running is None:
            running = self.running_emulator()
        record = read_json(self.root / "emulator.json", {}) if running else {}
        allocated = record.get("memory_mb")
        budget["active_mb"] = allocated if type(allocated) is int else None
        return budget

    def prepare_memory(self, memory_mb):
        """Update a stopped AVD and discard only incompatible Quick Boot snapshots.

        Older builds did not record the RAM used by snapshots; discard those once
        rather than restoring a snapshot with an unknown hardware allocation.
        Guest userdata and installed apps are never removed.
        """
        avd = self.avd_home / f"{self.avd}.avd"
        marker = avd / "aeroandroid-memory.json"
        previous = read_json(marker, {})
        snapshots = avd / "snapshots"
        if previous.get("memory_mb") != memory_mb and snapshots.exists():
            shutil.rmtree(snapshots)
        config_file = avd / "config.ini"
        lines = config_file.read_text().splitlines()
        updates = {"hw.ramSize": str(memory_mb), "hw.cpu.ncore": str(self.config["cores"]),
                   "hw.audioInput": "yes", "hw.audioOutput": "yes"}
        lines = [line for line in lines if line.split("=", 1)[0].strip() not in updates]
        lines.extend(f"{key}={value}" for key, value in updates.items())
        config_file.write_text("\n".join(lines) + "\n")
        atomic_json(marker, {"memory_mb": memory_mb})

    def webcam_flags(self):
        """Show the Mac's camera to Android's camera app when one is connected."""
        try:
            listing = self.run([self.tool("emulator"), "-webcam", "list"], timeout=5, check=False).stdout
        except SubsystemError:
            return []
        return ["-camera-back", "webcam0", "-camera-front", "webcam0"] if "webcam0" in listing else []

    def process_matches(self, record):
        pid = record.get("pid", 0)
        if type(pid) is not int or pid <= 1:
            return False
        r = self.run(["/bin/ps", "-p", str(pid), "-o", "lstart=", "-o", "stat="], check=False)
        fields = r.stdout.strip().rsplit(None, 1)
        return (r.returncode == 0 and len(fields) == 2 and not fields[1].startswith("Z")
                and fields[0].strip() == record.get("birth"))

    def log_tail(self, name, limit=1500):
        """The end of one of our log files, for an error message."""
        try:
            return (self.logs / name).read_text(errors="replace")[-limit:].strip()
        except OSError:
            return ""

    def spawn(self, argv, log_name):
        log = self.logs / log_name
        with log.open("ab", buffering=0) as f:
            p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=f, stderr=f,
                                 env=self.env, start_new_session=True)
        self.children[p.pid] = p
        deadline = time.monotonic() + 0.7   # a process that fails on its arguments usually does so within a moment
        while time.monotonic() < deadline:
            if p.poll() is not None:
                break
            time.sleep(0.02)
        if p.poll() is not None:
            raise SubsystemError(f"Runtime exited ({p.returncode}). {self.log_tail(log_name, 3000)}")
        birth = self.run(["/bin/ps", "-p", str(p.pid), "-o", "lstart="], check=False)
        if birth.returncode or not birth.stdout.strip():
            raise SubsystemError("Could not establish runtime process identity")
        return {"pid": p.pid, "birth": birth.stdout.strip(), "log": str(log)}

    def running_emulator(self):
        record = read_json(self.root / "emulator.json", {})
        return bool(record) and self.process_matches(record)

    def boot(self):
        if platform.system() != "Darwin":
            raise SubsystemError("This runtime requires a Mac")
        self.create()
        with self.locked():
            active = self.device()
            if not active and not self.running_emulator():
                self.select_start_port()
                memory = self.memory_budget()
                self.prepare_memory(memory["selected_mb"])
                argv = [self.tool("emulator"), "-avd", self.avd, "-port", str(self.config["port"]),
                        "-no-window", "-no-boot-anim", "-gpu", self.config["gpu"], "-accel", "on",
                        "-memory", str(memory["selected_mb"]), "-cores", str(self.config["cores"]),
                        "-no-metrics", *self.webcam_flags()]
                if not self.quick_boot:
                    argv.append("-no-snapshot")
                if self.config.get("magisk_ramdisk"):
                    ramdisk = Path(self.config["magisk_ramdisk"]).resolve()
                    expected_dir = self.magisk_image_dir.resolve()
                    if ramdisk.parent != expected_dir or not ramdisk.is_file():
                        raise SubsystemError("Invalid private Magisk ramdisk; run provision-mac.py")
                    descriptor = read_json(expected_dir / "ramdisk.json", {})
                    if descriptor.get("api") != self.api or descriptor.get("image_tag") != self.image_tag or descriptor.get("sha256") != hashlib.sha256(ramdisk.read_bytes()).hexdigest():
                        raise SubsystemError("Magisk ramdisk version or digest does not match")
                    argv += ["-ramdisk", str(ramdisk), "-feature", "-SystemAsRoot"]
                record = self.spawn(argv, "emulator.log")
                record.update({"memory_mb": memory["selected_mb"], "memory_mode": memory["mode"]})
                atomic_json(self.root / "emulator.json", record)
                self._avd_checked = False
                self._guest_prepared = None
            deadline = time.monotonic() + self.boot_timeout
            while time.monotonic() < deadline:
                if self.device() and self.adb("shell", "getprop", "sys.boot_completed", check=False).stdout.strip() == "1":
                    break
                if not self.running_emulator() and not self.device():
                    raise SubsystemError("Android stopped while starting. " + self.log_tail("emulator.log"))
                time.sleep(0.2)
            else:
                raise SubsystemError(f"Boot exceeded {self.boot_timeout} seconds; emulator left running for diagnosis "
                                     "(set ANDROID_SUBSYSTEM_BOOT_TIMEOUT to wait longer)")
            self.ready()
            # A headless guest's default display can remain asleep even after
            # boot completes. Wake its power group before opening app displays.
            self.prepare_guest()
            if self.storage_shares()["shares"]:
                self.start_storage_locked()
            return {"state": "running", "android": self.config["android"], "serial": self.serial}

    def windows(self):
        saved = read_json(self.root / "windows.json", {})
        return {k: v for k, v in saved.items() if self.process_matches(v)}

    def status(self):
        try:
            connected = self.device()
            booted = connected and self.adb("shell", "getprop", "sys.boot_completed", timeout=5,
                                          check=False).stdout.strip() == "1"
            state = "running" if booted else "booting" if connected or self.running_emulator() else "stopped"
            error = None
        except SubsystemError as e:
            state, error = "unavailable", str(e)
        running = self.running_emulator()
        return {"state": state, "error": error, "android": DEFAULTS["android"], "upgrade_needed": self.outdated,
                "serial": self.serial, "configured": self.configured() and not self.outdated,
                "runtime_process_active": running, "memory": self.memory_status(running),
                "windows": self.windows(), "config": self.config, "logs": str(self.logs),
                "adb": self.adb_endpoint(),
                "provision": read_json(self.root / "provision-report.json", {})}

    def adb_endpoint(self):
        """How adb reaches this Android: the subsystem's own adb, the device's serial and its local address.

        Reading it never starts Android and never fails. `adb` and `command` are None until an adb is installed.
        `address` is for another adb on this Mac (`adb connect`): the emulator serves adb on its console port + 1,
        on localhost only."""
        try:
            adb = self.tool("adb")
        except SubsystemError:
            adb = None
        address = f"127.0.0.1:{self.config['port'] + 1}"
        return {"adb": adb, "serial": self.serial, "address": address, "connect": f"adb connect {address}",
                "command": f"{shlex.quote(adb)} -s {self.serial}" if adb else None}

    def adb_terminal(self):
        """A script that opens a shell in which plain `adb` talks to this Android; the Mac app opens it in Terminal.

        Android is started when it is not running, so one click is enough. The script is written again on
        every call, because the port, and with it the serial, can differ from one start to the next."""
        self.boot()
        endpoint = self.adb_endpoint()
        serial = endpoint["serial"]
        lines = ["#!/bin/bash",
                 "# Written by aeroandroid every time it is opened; edits are lost.",
                 "# Opens a shell in which plain `adb` talks to the Android subsystem.",
                 # First on PATH: an adb of another version would restart the adb server the subsystem is using.
                 f"export PATH={shlex.quote(str(Path(endpoint['adb']).parent))}:\"$PATH\"",
                 f"export ANDROID_SERIAL={shlex.quote(serial)}",
                 "printf '%s\\n' " + " ".join(shlex.quote(text) for text in (
                     f"adb is connected to the Android subsystem ({serial}).",
                     "Try:  adb shell    adb install app.apk    adb logcat", "")),
                 "adb devices",
                 'exec "${SHELL:-/bin/zsh}"']
        script = self.root / "adb-terminal.command"
        temp = script.with_name(script.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            os.chmod(temp, 0o700)   # Terminal only runs a .command that is executable
            os.replace(temp, script)
        finally:
            temp.unlink(missing_ok=True)
        return {"script": str(script), **endpoint}

    def stop(self):
        with self.locked():
            # Validate device ownership before affecting any process.
            connected = self.device()
            self.stop_storage_locked(connected)
            for record in self.windows().values():
                self.terminate(record)
            atomic_json(self.root / "windows.json", {})
            graphics = read_json(self.root / "graphics.json", {})
            self.terminate(graphics)
            if connected and type(graphics.get("port")) is int:
                self.adb("forward", "--remove", f"tcp:{graphics['port']}", check=False)
            (self.root / "graphics.json").unlink(missing_ok=True)
            if connected:
                self.adb("emu", "kill", check=False)
            else:
                self.terminate(read_json(self.root / "emulator.json", {}))
            deadline = time.monotonic() + (90 if self.quick_boot else 15)   # Quick Boot saves RAM on exit
            while time.monotonic() < deadline:
                if not self.running_emulator() and not self.device() and not self.unconfirmed_shutdown():
                    break
                time.sleep(0.2)
            else:
                raise SubsystemError("Emulator has not stopped yet; settings remain locked")
            (self.root / "emulator.json").unlink(missing_ok=True)
            self._avd_checked = False
            self._guest_prepared = None
            for pid, child in list(self.children.items()):
                if child.poll() is not None:
                    child.wait()
                    self.children.pop(pid, None)
            return {"state": "stopped"}

    def prime(self):
        """Boot once with Quick Boot, then stop, so the first app launch restores a snapshot
        (seconds) instead of cold booting (minutes). Run at the end of every install."""
        self.stop()
        shutil.rmtree(self.avd_home / f"{self.avd}.avd/snapshots", ignore_errors=True)   # never restore a stale one
        (self.root / "quick-boot").touch()
        self.quick_boot = True
        self.boot()
        self.stop()
        return {"quick_boot": True}

    def native_session(self, package):
        package_name(package)
        self.boot()
        candidates = [Path(__file__).resolve().parents[1] / "MacBridge.apk",
                      Path(__file__).resolve().parents[1] / "artifacts/MacBridge.apk"]
        apk = next((p for p in candidates if p.is_file()), None)
        if apk is None:
            raise SubsystemError("MacBridge.apk is missing; build the guest bridge first")
        bridge_sha256 = hashlib.sha256(apk.read_bytes()).hexdigest()
        with self.locked():
            token_path = self.root / "surface-token"
            if not token_path.exists():
                # Created private from the start: the token is what lets a client use the graphics port.
                with os.fdopen(os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                    f.write(uuid.uuid4().hex + uuid.uuid4().hex)
            record = read_json(self.root / "graphics.json", {})
            forwards = self.adb("forward", "--list", check=False).stdout.splitlines()
            forward_line = f"{self.serial} tcp:{record.get('port')} tcp:7900"
            if not (record.get("bridge_sha256") == bridge_sha256
                    and self.process_matches(record) and forward_line in forwards):
                self.terminate(record)
                if type(record.get("port")) is int:
                    self.adb("forward", "--remove", f"tcp:{record['port']}", check=False)
                result = self.adb("install", "-r", str(apk), timeout=120)
                if "Success" not in result.stdout:
                    raise SubsystemError("Guest bridge install failed: " + result.stdout)
                self.communications_defaults_locked()
                self.adb("shell", "mkdir", "-p", "/data/local/tmp/mac-surface")
                self.adb("shell", "chmod", "700", "/data/local/tmp/mac-surface")
                self.adb("push", str(apk), "/data/local/tmp/mac-surface/bridge.apk", timeout=120)
                self.adb("push", str(token_path), "/data/local/tmp/mac-surface/token")
                self.adb("shell", "chmod", "600", "/data/local/tmp/mac-surface/token")
                self.adb("shell", "ime", "enable", COMPANION + "/.BridgeIme")
                self.adb("shell", "ime", "set", COMPANION + "/.BridgeIme")
                # Clean up only this bridge's stale guest process after an ADB disconnect.
                self.adb("shell", "sh", "-c", 'for p in $(pidof MacSurfaceBridge); do kill "$p"; done', check=False)
                command = "CLASSPATH=/data/local/tmp/mac-surface/bridge.apk app_process /system/bin --nice-name=MacSurfaceBridge dev.dan.androidsubsystem.SurfaceServer"
                (self.logs / "surface-bridge.log").write_text("")
                record = self.spawn([self.tool("adb"), "-s", self.serial, "shell", command], "surface-bridge.log")
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if "Mac Surface Bridge ready v1" in Path(record["log"]).read_text(errors="replace"):
                        break
                    if not self.process_matches(record):
                        raise SubsystemError("Guest surface bridge failed: " + Path(record["log"]).read_text(errors="replace")[-3000:])
                    time.sleep(0.1)
                else:
                    self.terminate(record)
                    raise SubsystemError("Guest surface bridge did not become ready; inspect surface-bridge.log")
                port = self.adb("forward", "tcp:0", "tcp:7900").stdout.strip()
                if not port.isdigit() or not 1024 <= int(port) <= 65535:
                    self.terminate(record)
                    raise SubsystemError("ADB did not allocate a valid graphics port")
                record.update({"port": int(port), "serial": self.serial,
                               "bridge_sha256": bridge_sha256})
                atomic_json(self.root / "graphics.json", record)
            w, h, dpi = map(int, re.split(r"[x/]", self.config["resolution"]))
            return {"port": record["port"], "token": token_path.read_text(), "version": 1,
                    "package": package, "width": min(w, 2560), "height": min(h, 2560), "dpi": dpi,
                    "fps": min(self.config["fps"], 60), "transport": "rgba-tcp-v1",
                    "frames": ["zlib", "rgba"]}

    def terminate(self, record):
        if self.process_matches(record):
            try:
                os.kill(record["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 5
            while self.process_matches(record) and time.monotonic() < deadline:
                time.sleep(0.05)
            child = self.children.pop(record["pid"], None)
            if child:
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self.children[record["pid"]] = child

    def apps(self):
        self.ready()
        # The companion supplies localized labels and icons. Use scrcpy as a fallback.
        try:
            data = self.bridge("apps")
            return {"apps": data["apps"]}
        except SubsystemError:
            output = self.run([self.tool("scrcpy"), "--serial", self.serial, "--list-apps"], timeout=60).stdout
            apps = []
            for line in output.splitlines():
                match = re.match(r"\s*[*-]\s+(.+?)\s{2,}([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)\s*$", line)
                if match:
                    apps.append({"label": match[1].strip(), "package": match[2]})
            if not apps:
                raise SubsystemError("Could not list apps; install the bundled Mac Bridge companion")
            return {"apps": sorted(apps, key=lambda a: a["label"].casefold())}

    def launch(self, package, label=None):
        package_name(package)
        self.boot()
        with self.locked():
            windows = self.windows()
            if package in windows:
                return {"package": package, "already_running": True, **windows[package]}
            help_text = self.run([self.tool("scrcpy"), "--help"]).stdout
            required = ["--new-display", "--start-app", "--display-ime-policy"]
            if any(flag not in help_text for flag in required):
                raise SubsystemError("scrcpy is too old; update it with brew upgrade scrcpy")
            title = (label or package).replace("\n", " ")[:120]
            argv = [self.tool("scrcpy"), "--serial", self.serial,
                    "--new-display=" + self.config["resolution"], "--start-app=" + package,
                    "--window-title=" + title, "--no-vd-system-decorations", "--display-ime-policy=local",
                    "--max-fps=" + str(self.config["fps"]), "--video-bit-rate=" + self.config["bitrate"],
                    "--video-codec=h264", "--audio-codec=raw"]
            if "--flex-display" in help_text:
                argv.append("--flex-display")
            if "--keep-active" in help_text:
                argv.append("--keep-active")
            record = self.spawn(argv, package + ".log")
            record.update({"package": package, "label": title})
            windows[package] = record
            atomic_json(self.root / "windows.json", windows)
            return record

    def close(self, package):
        package_name(package)
        with self.locked():
            windows = self.windows()
            if package in windows:
                self.terminate(windows.pop(package))
            atomic_json(self.root / "windows.json", windows)
            return {"package": package, "closed": True}

    def install(self, files):
        if not isinstance(files, list) or not files:
            raise SubsystemError("Select at least one APK")
        paths = [Path(p).expanduser().resolve() for p in files]
        if any(not p.is_file() or p.suffix.lower() != ".apk" for p in paths):
            raise SubsystemError("Every selected file must be an existing .apk; select all splits together")
        self.boot()
        with self.locked():
            args = ["install", "-r", str(paths[0])] if len(paths) == 1 else ["install-multiple", "-r", *map(str, paths)]
            # adb reports a failed install with a non-zero exit code and the reason on stderr.
            result = self.adb(*args, timeout=240, check=False)
            output = f"{result.stdout}\n{result.stderr}".strip()
            if "NO_MATCHING_ABIS" in output:
                abis = self.adb("shell", "getprop", "ro.product.cpu.abilist", check=False).stdout.strip() or self.abi
                raise SubsystemError(f"This app's native code does not match the CPU types of this Android system ({abis}). "
                                     "An Intel Mac needs ARM translation to run apps built only for arm64 (many games). "
                                     "Use an APK with x86_64 support, or explicitly opt into GPL components with "
                                     "./build.sh --with-gpl to enable ARM translation.")
            if result.returncode or "Success" not in result.stdout:
                raise SubsystemError(output[-2000:] or "APK installation failed")
            return {"installed": [p.name for p in paths]}

    def uninstall(self, package, app_path=None, destination=None):
        package_name(package)
        self.ready()
        self.close(package)
        with self.locked():
            result = self.adb("uninstall", package, timeout=90)
            if "Success" not in result.stdout:
                raise SubsystemError(result.stdout or "Uninstall failed")
            removed = self.remove_launchers(package, app_path, destination) if app_path and destination else []
            return {"uninstalled": package, "removed_launchers": removed}

    def remove_launchers(self, package, app_path, destination):
        """Delete the Mac apps this manager made for one Android package. Other bundles are left alone."""
        package_name(package)
        app = Path(app_path).resolve()
        removed = []
        folder = Path(destination).expanduser()
        if not folder.is_dir():
            return removed
        for bundle in sorted(folder.glob("*.app")):
            info = read_plist(bundle / "Contents/Info.plist")
            if info.get("AndroidPackage") != package:
                continue
            if Path(info.get("SubsystemAppPath", "")).resolve() != app:
                continue
            shutil.rmtree(bundle)
            removed.append(bundle.name)
        return removed

    def push(self, files):
        self.ready()
        paths = [Path(p).expanduser().resolve() for p in files]
        if not paths or any(not p.is_file() for p in paths):
            raise SubsystemError("Select existing files to import")
        imported = []
        with self.locked():
            for path in paths:
                # Normalize names to avoid adb remote-shell ambiguity, keep human-readable names.
                name = re.sub(r"[^A-Za-z0-9._ -]", "_", path.name)
                target = shared_path("/sdcard/Download/MacBridge/" + name)
                if self.adb("shell", "test", "-e", target, check=False).returncode == 0:
                    target = shared_path("/sdcard/Download/MacBridge/" + uuid.uuid4().hex[:8] + "-" + name)
                self.adb("push", str(path), target, timeout=240)
                imported.append(target)
            return {"imported": imported}

    def files(self):
        self.ready()
        out = self.adb("shell", "find", "/sdcard/Download/MacBridge", "-maxdepth", "1", "-type", "f").stdout
        return {"files": [s for s in out.splitlines() if s.startswith("/sdcard/Download/MacBridge/")]}

    def storage_shares(self):
        """Explicitly selected host directories; listing never starts Android."""
        saved = read_json(self.root / "storage-shares.json", {"shares": []})
        shares = saved.get("shares") if isinstance(saved, dict) else None
        if not isinstance(shares, list):
            raise SubsystemError("Invalid shared folder configuration")
        for share in shares:
            if (not isinstance(share, dict) or not re.fullmatch(r"[a-f0-9]{32}", str(share.get("id", "")))
                    or not isinstance(share.get("path"), str) or not Path(share["path"]).is_absolute()
                    or not isinstance(share.get("name"), str) or type(share.get("read_only")) is not bool):
                raise SubsystemError("Invalid shared folder configuration")
        record = read_json(self.root / "storage-service.json", {})
        return {"shares": shares, "running": bool(record) and self.process_matches(record)}

    def communications_defaults_locked(self):
        """Route Android dial/send intents to our SIP client, without cellular fallback."""
        roles = {}
        for key, role in (("phone", "android.app.role.DIALER"), ("messages", "android.app.role.SMS")):
            attempt = self.adb("shell", "cmd", "role", "add-role-holder", "--user", "0", role, COMPANION,
                               check=False)
            holders = self.adb("shell", "cmd", "role", "get-role-holders", "--user", "0", role, check=False)
            roles[key] = {"selected": COMPANION in holders.stdout.splitlines(),
                          "detail": "" if attempt.returncode == 0 else "Use the default-app button in SIP settings"}
        atomic_json(self.root / "communications.json", roles)
        return roles

    def configure_communications(self):
        self.ready()
        with self.locked():
            return self.communications_defaults_locked()

    def companion_installed(self):
        return self.adb("shell", "pm", "path", COMPANION, check=False).stdout.startswith("package:")

    def install_companion_locked(self):
        """Install the bundled guest bridge, while the controller lock is held."""
        result = self.adb("install", "-r", str(self.storage_apk()), timeout=120)
        if "Success" not in result.stdout:
            raise SubsystemError("Guest bridge install failed: " + result.stdout)
        self.communications_defaults_locked()

    def share_folder(self, path, read_only=False):
        if not isinstance(path, str) or not Path(path).is_absolute() or type(read_only) is not bool:
            raise SubsystemError("Choose an absolute folder path and a read-only setting")
        folder = Path(path).resolve(strict=True)
        if not folder.is_dir():
            raise SubsystemError("Only folders can be shared")
        with self.locked():
            shares = self.storage_shares()["shares"]
            existing = next((share for share in shares if share["path"] == str(folder)), None)
            if existing:
                existing["read_only"] = read_only
            else:
                shares.append({"id": uuid.uuid4().hex, "name": folder.name or str(folder),
                               "path": str(folder), "read_only": read_only})
            atomic_json(self.root / "storage-shares.json", {"shares": shares})
            if self.device():
                self.start_storage_locked()
            return self.storage_shares()

    def unshare_folder(self, share_id):
        if not isinstance(share_id, str) or not re.fullmatch(r"[a-f0-9]{32}", share_id):
            raise SubsystemError("Invalid shared folder ID")
        with self.locked():
            shares = self.storage_shares()["shares"]
            atomic_json(self.root / "storage-shares.json", {"shares": [s for s in shares if s["id"] != share_id]})
            connected = self.device()
            if self.storage_shares()["shares"]:
                if connected:
                    self.start_storage_locked()  # refresh Android's roots without restarting its apps
            else:
                self.stop_storage_locked(connected)
            return self.storage_shares()

    def storage_apk(self):
        base = Path(__file__).resolve().parents[1]
        apk = next((p for p in (base / "MacBridge.apk", base / "artifacts/MacBridge.apk") if p.is_file()), None)
        if apk is None:
            raise SubsystemError("MacBridge.apk is missing; rebuild the guest bridge first")
        return apk

    def start_storage(self):
        if not self.storage_shares()["shares"]:
            raise SubsystemError("Choose a Mac folder to share first")
        self.boot()  # boot also restores the tunnel for exported apps and subsequent starts
        return self.storage_shares()

    def start_storage_locked(self):
        """Connect the SAF provider to live host files, while the controller lock is held."""
        apk = self.storage_apk()
        digest = hashlib.sha256(apk.read_bytes()).hexdigest()
        token_file = self.root / "storage-token"
        if not token_file.exists():
            with os.fdopen(os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write(uuid.uuid4().hex + uuid.uuid4().hex)
        token = token_file.read_text().strip()
        os.chmod(token_file, 0o600)
        if not re.fullmatch(r"[a-f0-9]{64}", token):
            raise SubsystemError("Invalid private storage token")
        record = read_json(self.root / "storage-service.json", {})
        emulator = read_json(self.root / "emulator.json", {})
        identity = {key: emulator.get(key) for key in ("pid", "birth")}
        if not (record and type(record.get("port")) is int and 1024 <= record["port"] <= 65535
                and self.process_matches(record) and record.get("bridge_sha256") == digest
                and record.get("emulator") == identity):
            self.stop_storage_locked(False)
            result = self.adb("install", "-r", str(apk), timeout=120)
            if "Success" not in result.stdout:
                raise SubsystemError("Storage bridge install failed: " + result.stdout)
            self.communications_defaults_locked()
            service = Path(__file__).with_name("storage_service.py")
            if not service.is_file():
                raise SubsystemError("Storage service is missing; rebuild the Mac app")
            port_file = self.root / "storage-port.json"
            port_file.unlink(missing_ok=True)
            arguments = [sys.executable, str(service), "--root", str(self.root)]
            if type(emulator.get("pid")) is int and emulator.get("birth"):
                arguments.append("--watch-emulator")
            record = self.spawn(arguments, "storage-service.log")
            record.update({"bridge_sha256": digest, "emulator": identity})
            atomic_json(self.root / "storage-service.json", record)
            deadline = time.monotonic() + 10
            while not port_file.exists() and time.monotonic() < deadline:
                if not self.process_matches(record):
                    raise SubsystemError("Storage service stopped: " + self.log_tail("storage-service.log"))
                time.sleep(0.1)
            port = read_json(port_file, {}).get("port")
            if type(port) is not int or not 1024 <= port <= 65535:
                self.stop_storage_locked(False)
                raise SubsystemError("Storage service did not publish a local port")
            record["port"] = port
            atomic_json(self.root / "storage-service.json", record)
        # Reapply after ADB restarts or snapshot restores, even when the host service was reused.
        self.adb("reverse", "tcp:7901", f"tcp:{record['port']}")
        configured = self.adb("shell", "content", "call", "--uri", f"content://{AUTHORITY}",
                              "--method", "storage-config", "--arg", token)
        if "configured=true" not in configured.stdout:
            self.stop_storage_locked(True)
            raise SubsystemError("Android storage provider did not accept the connection; rebuild the guest bridge")

    def stop_storage_locked(self, connected):
        record = read_json(self.root / "storage-service.json", {})
        self.terminate(record)
        if connected and record:
            self.adb("reverse", "--remove", "tcp:7901", check=False)
            self.adb("shell", "content", "call", "--uri", f"content://{AUTHORITY}",
                     "--method", "storage-config", "--arg", "", check=False)
        (self.root / "storage-service.json").unlink(missing_ok=True)
        (self.root / "storage-port.json").unlink(missing_ok=True)

    def pull(self, remote, destination):
        self.ready()
        shared_path(remote)
        dest = Path(destination).expanduser().resolve()
        if not dest.is_dir():
            raise SubsystemError("Choose an existing destination folder")
        output = dest / PurePosixPath(remote).name
        if output.exists():
            raise SubsystemError(f"Destination exists; refusing to overwrite {output.name}")
        # Directory passing keeps leading option-like names from becoming adb options.
        self.adb("pull", remote, str(dest) + "/", timeout=240)
        return {"exported": str(output)}

    @staticmethod
    def bridge_payload(output):
        match = re.search(r"payload=([A-Za-z0-9+/=]+)", output)
        if not match:
            raise SubsystemError("Mac Bridge companion unavailable; rebuild the guest bridge and try again")
        try:
            data = json.loads(base64.b64decode(match[1], validate=True))
        except (ValueError, UnicodeError) as e:
            raise SubsystemError("Invalid companion response") from e
        if not isinstance(data, dict):
            raise SubsystemError("Invalid companion response")
        if data.get("error"):
            message = data["error"]
            raise SubsystemError(message if isinstance(message, str) else "Android rejected the bridge request")
        return data

    def bridge(self, endpoint):
        if endpoint not in {"apps", "notifications", "status", "widget-providers", "widgets"}:
            raise SubsystemError("Unknown bridge endpoint")
        result = self.adb("shell", "content", "query", "--uri", f"content://{AUTHORITY}/{endpoint}")
        return self.bridge_payload(result.stdout)

    def widget_call(self, method, params):
        if method not in {"widget-create", "widget-resize", "widget-delete"}:
            raise SubsystemError("Unknown widget operation")
        result = self.adb("shell", "content", "call", "--uri", f"content://{AUTHORITY}",
                          "--method", method, "--arg", json.dumps(params, separators=(",", ":")))
        return self.bridge_payload(result.stdout)

    @staticmethod
    def checked_widget(value):
        if not isinstance(value, dict):
            raise SubsystemError("Invalid widget response; rebuild the guest bridge")
        try:
            widget_id(value.get("id"))
            widget_provider(value.get("provider"))
            if any(type(value.get(key)) is not int or not 64 <= value[key] <= 2560
                   for key in ("width_dp", "height_dp")):
                raise SubsystemError("Invalid widget dimensions")
            if any(type(value.get(key)) is not bool for key in ("bound", "configured")):
                raise SubsystemError("Invalid widget setup state")
        except SubsystemError as e:
            raise SubsystemError("Invalid widget response; rebuild the guest bridge") from e
        return value

    def widget_inventory(self):
        data = self.bridge("widgets")
        if not isinstance(data.get("widgets"), list):
            raise SubsystemError("Widget hosting is unavailable; rebuild the guest bridge")
        records = [self.checked_widget(value) for value in data["widgets"]]
        if len({value["id"] for value in records}) != len(records):
            raise SubsystemError("The guest bridge returned duplicate widget IDs")
        return records

    def widget_providers(self):
        # Opening the picker is an explicit request to start Android and install
        # the current AppWidgetHost bridge, unlike background inventory polling.
        self.native_session(COMPANION)
        data = self.bridge("widget-providers")
        providers = data.get("providers")
        if not isinstance(providers, list):
            raise SubsystemError("Widget hosting is unavailable; rebuild the guest bridge")
        for provider in providers:
            if not isinstance(provider, dict):
                raise SubsystemError("Invalid widget provider response")
            widget_provider(provider.get("provider"))
        return {"providers": providers}

    def widgets(self):
        """Observe guest-owned instances without ever starting the VM or bridge."""
        if not self.device():
            return {"widgets": [], "running": False}
        self.ready()
        return {"widgets": self.widget_inventory(), "running": True}

    def add_widget(self, provider, width_dp, height_dp):
        component = widget_provider(provider)
        widget_size(width_dp, height_dp)
        self.native_session(COMPANION)
        with self.locked():
            self.ready()
            installed = self.bridge("widget-providers").get("providers")
            if not isinstance(installed, list):
                raise SubsystemError("Widget hosting is unavailable; rebuild the guest bridge")
            if not any(isinstance(item, dict) and widget_provider(item.get("provider")) == component
                       for item in installed):
                raise SubsystemError("This Android widget provider is no longer installed")
            result = self.widget_call("widget-create", {"provider": provider, "width_dp": width_dp,
                                                        "height_dp": height_dp})
            record = self.checked_widget(result.get("widget"))
            if widget_provider(record["provider"]) != component:
                raise SubsystemError("The guest bridge created a different widget provider")
            return {"widget": record}

    def resize_widget(self, identifier, width_dp, height_dp):
        widget_id(identifier)
        widget_size(width_dp, height_dp)
        self.native_session(COMPANION)
        with self.locked():
            self.ready()
            result = self.widget_call("widget-resize", {"id": identifier, "width_dp": width_dp,
                                                        "height_dp": height_dp})
            record = self.checked_widget(result.get("widget"))
            if record["id"] != identifier:
                raise SubsystemError("The guest bridge resized a different widget")
            return {"widget": record}

    def delete_widget(self, identifier):
        widget_id(identifier)
        self.native_session(COMPANION)
        with self.locked():
            self.ready()
            result = self.widget_call("widget-delete", {"id": identifier})
            if result.get("deleted") is not True:
                raise SubsystemError("The guest bridge did not delete the widget")
            return {"deleted": True, "id": identifier}

    def widget_session(self, identifier, configure=False):
        widget_id(identifier)
        session = self.native_session(COMPANION)
        with self.locked():
            self.ready()
            record = next((record for record in self.widget_inventory() if record["id"] == identifier), None)
            if record is None:
                raise SubsystemError("This Android widget no longer exists; refresh the widget list")
            session.update({"widget_id": identifier, "width": record["width_dp"], "height": record["height_dp"],
                            "dpi": 160, "fps": max(15, min(session["fps"], 60)),
                            "widget_setup": configure or not record["bound"] or not record["configured"],
                            "widget_configure": configure})
            return session

    def app_icon(self, package):
        """512x512 PNG of an installed app's launcher icon, rendered by the guest bridge.

        A new Android has no guest bridge until an app window, a shared folder or the manager's Start
        installs it. The first APK someone double-clicks comes before all of those, so install it here."""
        package_name(package)
        try:
            return self.icon_from_bridge(package)
        except SubsystemError:
            if self.companion_installed():
                raise
        with self.locked():
            self.install_companion_locked()
        return self.icon_from_bridge(package)

    def icon_from_bridge(self, package):
        result = self.adb("shell", "content", "query", "--uri", f"content://{AUTHORITY}/icon?package={package}")
        match = re.search(r"payload=([A-Za-z0-9+/=]+)", result.stdout)
        if not match:
            raise SubsystemError("Mac Bridge companion unavailable")
        try:
            return base64.b64decode(json.loads(base64.b64decode(match[1], validate=True))["icon"], validate=True)
        except (ValueError, KeyError, TypeError) as e:
            raise SubsystemError("Invalid companion response") from e

    def apk_info(self, files):
        """Package name and label of an APK (the first split that is launchable), via aapt2."""
        tools = sorted(self.sdk.glob("build-tools/*/aapt2"))
        if not tools:
            raise SubsystemError("Missing aapt2. Open Android Subsystem and install Android from the app.")
        for path in files:
            out = self.run([str(tools[-1]), "dump", "badging", str(path)], timeout=60, check=False).stdout
            package = re.search(r"^package: name='([^']+)'", out, re.MULTILINE)
            if package and "launchable-activity:" in out and PACKAGE.fullmatch(package[1]):
                labels = dict(re.findall(r"^application-label(?:-([A-Za-z-]+))?:'(.*)'$", out, re.MULTILINE))
                return {"package": package[1], "label": labels.get("") or package[1]}
        raise SubsystemError("This APK has no launchable app")

    def notifications(self):
        self.ready()
        data = self.bridge("notifications")
        return {"notifications": data.get("notifications", [])}

    def notification_settings(self):
        self.ready()
        # Permission is granted through Android's own settings UI.
        return self.launch(COMPANION, "Mac Bridge · Notification settings")

    def export_launcher(self, package, label, app_path, destination, replace=False):
        """A real Mac app for one Android app: own Dock icon, opens only that app's window."""
        package_name(package)
        app = Path(app_path).resolve()
        binary = app / "Contents/MacOS/AndroidSubsystem"
        if not binary.is_file():
            raise SubsystemError("Build the Mac app before exporting launchers")
        folder = Path(destination).expanduser().resolve()
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w .-]", "_", label, flags=re.UNICODE).strip(" .")[:60] or package
        # Two different apps can share a name: the second one is told apart by the end of its package name.
        for target in (folder / f"{safe}.app", folder / f"{safe} ({package.rsplit('.', 1)[-1]}).app"):
            if not target.exists():
                break
            if read_plist(target / "Contents/Info.plist").get("AndroidPackage") == package:
                if not replace:
                    raise SubsystemError("This launcher already exists")
                break
        else:
            raise SubsystemError(f"A different app named {target.name} already exists in {folder}")
        icon = icns_from_png(self.app_icon(package))
        # Build the app in a hidden folder beside its destination and move it into place whole. A step that
        # fails (no icon, codesign) then costs neither the Mac app that is already there nor leaves half of one.
        staging = Path(tempfile.mkdtemp(prefix=".aeroandroid-", dir=folder))
        try:
            self.build_launcher(staging / target.name, package, label, app, binary, icon)
            previous = staging / "replaced"   # not an .app name, so it cannot be the new bundle's own name
            if target.exists():
                os.rename(target, previous)
            try:
                os.rename(staging / target.name, target)
            except OSError:
                if previous.exists():
                    os.rename(previous, target)
                raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self.run(["/usr/bin/touch", str(target)], check=False)   # make Finder and the Dock reread the icon
        return {"launcher": str(target)}

    def build_launcher(self, bundle, package, label, app, binary, icon):
        """Write and sign one launcher bundle at `bundle`, which must not exist yet."""
        contents = bundle / "Contents"
        (contents / "MacOS").mkdir(parents=True)
        (contents / "Resources").mkdir()
        shutil.copy2(binary, contents / "MacOS/AndroidSubsystem")
        (contents / "Resources/AppIcon.icns").write_bytes(icon)
        manager = read_plist(app / "Contents/Info.plist")
        info = {"CFBundleDevelopmentRegion": "en", "CFBundleIdentifier": "dev.dan.androidsubsystem.app." + package,
                "CFBundleName": label, "CFBundleDisplayName": label, "CFBundleIconFile": "AppIcon",
                "CFBundleExecutable": "AndroidSubsystem", "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": manager.get("CFBundleShortVersionString", "1"),
                "CFBundleVersion": manager.get("CFBundleVersion", "1"),
                "NSHumanReadableCopyright": manager.get("NSHumanReadableCopyright", ""),
                "LSMinimumSystemVersion": "14.0", "NSHighResolutionCapable": True,
                "NSCameraUsageDescription": "This Android app can use the Mac camera.",
                "NSMicrophoneUsageDescription": "This Android app can use the Mac microphone for SIP calls.",
                "AndroidPackage": package, "SubsystemAppPath": str(app)}
        with (contents / "Info.plist").open("wb") as f:
            plistlib.dump(info, f)
        self.run(["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)])

    def refresh_launchers(self, app_path, destination):
        """After the manager is updated, bring the Mac apps it made up to date: same binary, same version.

        Each launcher holds its own copy of the manager's executable, so an update would otherwise never
        reach them. The new binary goes in under a new inode, so a launcher that is running is not disturbed."""
        app = Path(app_path).resolve()
        binary = app / "Contents/MacOS/AndroidSubsystem"
        manager = read_plist(app / "Contents/Info.plist")
        version = manager.get("CFBundleShortVersionString")
        refreshed = []
        if not binary.is_file() or not version:
            return {"refreshed": refreshed}
        for bundle in sorted(Path(destination).expanduser().glob("*.app")):
            info = read_plist(bundle / "Contents/Info.plist")
            if not info.get("AndroidPackage") or Path(info.get("SubsystemAppPath", "")).resolve() != app:
                continue
            if info.get("CFBundleShortVersionString") == version:
                continue
            fresh = bundle / "Contents/MacOS/.AndroidSubsystem.new"
            try:   # one launcher that cannot be updated must not stop the others
                shutil.copy2(binary, fresh)
                os.replace(fresh, bundle / "Contents/MacOS/AndroidSubsystem")
                for key in ("CFBundleShortVersionString", "CFBundleVersion", "NSHumanReadableCopyright"):
                    if key in manager:
                        info[key] = manager[key]
                with (bundle / "Contents/Info.plist").open("wb") as f:
                    plistlib.dump(info, f)
                self.run(["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)])
            except (OSError, SubsystemError):
                fresh.unlink(missing_ok=True)
                continue
            refreshed.append(bundle.name)
        return {"refreshed": refreshed}

    def install_app(self, files, app_path, destination):
        """Install APK(s) and leave a ready-to-open Mac app for them in `destination`."""
        paths = [Path(p).expanduser().resolve() for p in files] if isinstance(files, list) else []
        info = self.apk_info(paths) if paths else None
        installed = self.install(files)
        launcher = self.export_launcher(info["package"], info["label"], app_path, destination, replace=True)
        return {**installed, **info, **launcher}


class Parameters(dict):
    """The parameters of one request. A required one that is absent is named, instead of a bare KeyError."""

    def __missing__(self, key):
        raise SubsystemError(f"Missing parameter: {key}")


def dispatch(controller, action, params):
    params = Parameters(params)
    table = {"diagnostic": lambda: controller.diagnostic(), "status": lambda: controller.status(),
             "configure": lambda: controller.configure(params), "create": lambda: controller.create(),
             "boot": lambda: controller.boot(), "stop": lambda: controller.stop(),
             "apps": lambda: controller.apps(), "launch": lambda: controller.launch(params["package"], params.get("label")),
             "native-session": lambda: controller.native_session(params["package"]),
             "widget-providers": lambda: controller.widget_providers(), "widgets": lambda: controller.widgets(),
             "add-widget": lambda: controller.add_widget(params["provider"], params["width_dp"], params["height_dp"]),
             "resize-widget": lambda: controller.resize_widget(params["id"], params["width_dp"], params["height_dp"]),
             "delete-widget": lambda: controller.delete_widget(params["id"]),
             "widget-session": lambda: controller.widget_session(params["id"]),
             "configure-widget": lambda: controller.widget_session(params["id"], configure=True),
             "close": lambda: controller.close(params["package"]), "install": lambda: controller.install(params["files"]),
             "uninstall": lambda: controller.uninstall(params["package"], params.get("app_path"), params.get("destination")),
             "push": lambda: controller.push(params["files"]),
             "files": lambda: controller.files(), "pull": lambda: controller.pull(params["remote"], params["destination"]),
             "storage-shares": lambda: controller.storage_shares(),
             "share-folder": lambda: controller.share_folder(params["path"], params.get("read_only", False)),
             "unshare-folder": lambda: controller.unshare_folder(params["id"]),
             "start-storage": lambda: controller.start_storage(),
             "configure-communications": lambda: controller.configure_communications(),
             "notifications": lambda: controller.notifications(), "notification-settings": lambda: controller.notification_settings(),
             "export-launcher": lambda: controller.export_launcher(params["package"], params["label"], params["app_path"], params["destination"]),
             "prime": lambda: controller.prime(), "adb-terminal": lambda: controller.adb_terminal(),
             "refresh-launchers": lambda: controller.refresh_launchers(params["app_path"], params["destination"]),
             "install-app": lambda: controller.install_app(params["files"], params["app_path"], params["destination"])}
    if action not in table:
        raise SubsystemError("Unknown action")
    return table[action]()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action")
    parser.add_argument("params", nargs="?", default="{}")
    parser.add_argument("--root")
    args = parser.parse_args()
    try:
        params = json.loads(args.params)
        if not isinstance(params, dict):
            raise SubsystemError("Parameters must be a JSON object")
        controller = Controller(args.root)
        controller.quick_boot = (controller.root / "quick-boot").is_file()
        result = dispatch(controller, args.action, params)
        print(json.dumps({"ok": True, "data": result}, ensure_ascii=False))
    except (SubsystemError, ValueError, KeyError, TypeError, OSError) as e:
        print(json.dumps({"ok": False, "error": str(e), "code": getattr(e, "code", None)}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
