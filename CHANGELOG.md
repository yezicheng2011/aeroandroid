# Changelog

## Unreleased

- First-run Android install no longer stops when Google's current SDK catalog moves or drops a pinned archive. The downloaded zip is still checked by SHA-256. Command-line tools 23.0 are accepted after `cmdline-tools;latest` moves on, and platform-tools or the emulator can be registered from the lock when the catalog no longer lists that exact revision.
- Compress app and widget frames with zlib when the Mac asks for it. A typical interface frame shrinks by more than an order of magnitude, so the 60 FPS cap is usable for ordinary apps. Frames that do not shrink stay raw RGBA. The Mac checks the zlib wrapper, uncompressed size and Adler-32 before drawing.
- New installs default to a 60 FPS cap. An existing saved FPS value is kept.
- Opening an app window applies the guest wake and display settings in one adb call, waits less after the emulator process starts, and polls boot completion every 0.2 s. The app library reuses cached 64 px icons until the Android package changes.
- Installing or dropping an APK in the manager window also creates that app's Mac app in `~/Applications`. Uninstalling the Android app removes the Mac app this manager created for it.

## 1.2.1

- Fix the in-app Android setup stopping at 93% on macOS's built-in Python (`/usr/bin/python3`, 3.9.6) with `TypeError: extractall() got an unexpected keyword argument 'filter'`. The JDK and scrcpy archives are extracted with tarfile's `data` filter when Python has it, and otherwise with an equivalent checked extraction that refuses absolute paths, `..` components, device files and links that leave the destination, and keeps executable bits and the JDK's internal symlinks.
- Retry after a failed setup reuses the verified downloads in `~/Library/Application Support/AndroidSubsystem/download-cache` (nothing is downloaded again) and extracts over the partial install.
- All bundled Python scripts are checked for Python 3.9 compatibility; a test covers the extraction with and without tarfile filters.

## 1.2.0

- The package script checks the ad-hoc signature from a saved `codesign -dv` report. Searching that report through a pipe made `package-pkg.sh` exit 141 under `pipefail`.

- Distribute a macOS `.pkg` instead of a disk image. The package is ad-hoc signed when possible, and is not notarized: Gatekeeper reports an unidentified or unsafe developer, and the package is allowed in System Settings → Privacy & Security. The app installs to `/Applications`.
- Run the Android component download from inside the app, with an on-screen progress bar. The installer script is bundled in the app. The Android SDK license is shown before the download.
- Choose the download mirror from the public IP's country. Mainland China uses the existing China mirrors. Every other country, and a failed lookup, uses the official source. There is no mirror prompt.

- **adb in one click.** Settings has an ADB section: **Open Terminal with adb** starts Android if needed and opens a Terminal where plain `adb shell`, `adb install` and `adb logcat` reach the subsystem (its own `adb` first on `PATH`, `ANDROID_SERIAL` set). It also shows the device's serial and local address for your own adb or Android Studio, and copies the full adb command. Before, the adb binary had to be found inside Application Support and the serial was not shown anywhere. `status` reports the same details and the new `adb-terminal` action writes the script. See `docs/ADB.md`.

- **Fixes from a review of the install path:**
  - The first APK double-clicked on a new install gets its Mac app. Building it asks the Android-side bridge for the app's icon, but nothing had installed the bridge yet (only opening an app window, sharing a folder or pressing Start did), so the install ended with "Mac Bridge companion unavailable" although the APK itself was installed. The bridge is now installed when it is missing.
  - Updating an app no longer deletes its Mac app before the new one is ready. The old app was removed first, so a failure after that (no icon, signing) left no Mac app at all, or half of one that then blocked the name. The new app is built beside the old one and moved into place whole.
  - A shared folder still lists when a file in it is deleted on the Mac during the listing. The whole folder used to fail with "No such file or directory".
  - `./build.sh --mirror` or `--android` without a value says so and prints the usage. It used to exit without a word.
  - A damaged `installed-runtime.json` (a crash or a full disk while it was written) no longer stops every later install with "Expecting value: line 1 column 1". The runtime is installed again, and the file is now written in one step.
  - The controller names a missing request parameter ("Missing parameter: package") instead of answering with only `'package'`.

- Host real Android AppWidgets in retained Mac desktop windows with live updates, standard bind/configuration flows, input, saved positions and size reporting. Add a Widgets picker and independent instances; keep provider app launches in the same live surface with explicit Android Back navigation.
- Build an original interactive widget probe in CI and test Java-to-Swift transport interoperability for small widget frames.

- Add original SIP Phone and SIP Messages using the user's own account, with verified TLS/TCP signaling, G.711 RTP, encrypted account-password storage and Android default-role integration. Messages use SIP MESSAGE; carrier SMS requires a provider gateway. Enable emulator audio input and add Mac microphone usage descriptions. No SIP/codec dependency is added.

- Share selected Mac folders directly through Android's document picker, with read/write or read-only access, seeking, in-place saves and no whole-file staging. Add native folder management, automatic reconnect, immediate revocation and protection against replacing an already open file. Retain the legacy copy exchange for apps without document-picker support.
- Compile the Java guest bridge against the pinned Android SDK in CI, alongside Python/shell and native Swift checks.

- Choose a host-aware Android memory budget at startup, with configurable automatic bounds and a Manual mode. Preserve existing explicit allocations. Show the active budget and next-start estimate, and discard incompatible Quick Boot snapshots without deleting userdata when the budget changes. Live VM resizing is not supported.
- Use English throughout the Mac UI, including installations with an old Chinese preference.
- Default to AOSP only. Optional root, microG and pre-installed apps require explicit `--with-gpl`. Fix fresh-cache AOSP installs requiring skipped provisioning archives.
- Keep the Apache-2.0 license and existing attribution. Add no third-party dependency; document the separate Android and JDK licenses without claiming a GPL-free runtime.

## 1.1.0

- The DMG installer is `Install aeroandroid.command`. Its prompts, the other `.command` scripts, and the install notes are English. Copyright attribution is daniel.ye. The installed app is `~/Applications/Android Subsystem.app`; the copy in the DMG is only a sample. Gatekeeper reports that it cannot verify the developer (ad-hoc signature).
- **Old installs are upgraded instead of stopping.** A Mac with the old Google-image setup (from the 0.2 releases: saved settings with `"android": 16` and no image type) used to fail with "Legacy Google image is retained only for migration". The app now switches to Android 17, keeps the old apps and data as a backup, and keeps your settings. If Android 17 is not installed yet it says to run the installer once, instead of showing a dead end.
- **English by default.** The app no longer follows the system language: it is English unless Chinese is chosen in Settings, and a missing string falls back to English (it used to fall back to Chinese, and also chose Chinese for any language other than English). The Dock and Finder name is "Android Subsystem" (it used to be a Chinese name), the app's base language is pinned to English, and the notification-settings screen inside Android is English.
- **Android 16 is removed; Android 17 is the only version.** Settings shows "Android 17 · API 37" instead of a picker; `build.sh --android 16` is refused (`--android 17` still works) and the "retry on Android 16" prompt is gone; the Android 16 locks and the `--android` option of the helper scripts are gone; `scripts/runtime-lock-17.json` and `runtime-lock-17-x86_64.json` became `runtime-lock.json` and `runtime-lock-x86_64.json`. A Mac that still has Android 16 is upgraded by running the installer once: it installs Android 17, keeps your settings, deletes the Android 16 system image, and keeps the Android 16 apps and data as a backup in `~/Library/Application Support/AndroidSubsystem/avd/`. Until then the app says what to do instead of failing, and the old install can still be stopped. The shared SDK downloads moved from `runtime-cache/android16-macos/` to `runtime-cache/sdk-macos/`: the installer renames your existing folder (nothing is downloaded again) and deletes the Android 16 emulator and system image zips from it.
- A test fails the build if the English text is missing a string the Chinese text has, or if Chinese is left in a user-facing file or file name.
- **A more modern logo that follows dark and light mode.** The "a" is frosted glass with a soft shadow, trailing three streaks of wind that fade in like motion trails, on a squircle tile (the shape of a macOS app icon). Light look: white glass on a blue-to-mint tile. Dark look: a glowing azure-to-mint "a" on a deep navy tile with soft corner glows and a thin lit rim. `assets/logo.svg` switches by itself with the viewer's theme (a `prefers-color-scheme` rule inside the file); `logo-light.svg` and `logo-dark.svg` are the two fixed looks, and the README picks between them with `<picture>`, which GitHub switches with its own theme setting. The Dock/Finder icon (`AppIcon.icns`, `logo-1024.png`) is the new light look; it stays one image because macOS does not switch a classic `.icns` between light and dark. The manager window draws the same logo in SwiftUI (`Logo.swift`) instead of a generic symbol. `scripts/make-logo.py` writes the SVGs (standard library only) and, with `--raster`, the PNG and ICNS (Pillow and numpy) from the same numbers; tests fail if any of them, or the SwiftUI drawing, drift from the generator.
- **Fixes from a full review of the app:**
  - Installing an app the CPU cannot run (arm64-only code on an Intel Mac) now shows the ARM-translation explanation. `adb` reports a failed install with a non-zero exit code and the reason on stderr, so the old check for `NO_MATCHING_ABIS` never saw it and the raw adb text was shown.
  - Two Android apps with the same name get separate Mac apps (`Notes.app`, `Notes (notes2).app`) instead of an error.
  - A bad `ANDROID_SUBSYSTEM_BOOT_TIMEOUT` no longer crashes the controller, and an empty `PATH` entry (no JDK configured) no longer puts the current folder on `PATH`.
  - The graphics token file is created private from the start; before, it was world-readable for a moment.
  - When Android stops while starting, the error ends with the end of `emulator.log`, which is usually the reason (for example no hardware acceleration).
  - One Mac app that cannot be refreshed after an update no longer stops the others from being refreshed.
  - The installer writes `config.json` in one step (a crash cannot leave a torn file), drops a stale Magisk ramdisk when the Android version changes, and reports an unreadable config instead of a traceback.
  - Error messages that told people to run `setup-mac.sh` now say to run the installer again.
  - APKs opened while the APK installer is busy are queued; they used to be dropped when the helper quit at the end of the first install.
  - The Android-side screen bridge no longer throws away the last picture of a burst: a change that landed inside the frame interval (the last typed letter, the end of a scroll) was never sent, so the Mac window could stay on a stale picture until something else changed. The newest picture now waits for its turn.

## 1.0.1

- Fix `build.sh` exiting on every run except `--help` with `lock_file: unbound variable` under `set -u`. The lock path is assigned before it is exported. Introduced in 0288525.
- The release workflow no longer ignores a failing `build.sh --check`.
- Pull requests and pushes run unit tests, `bash -n`, shellcheck, and a macOS `swift build`.
- Controller port tests bind a port that is actually free, and skip when the emulator port range is busy. `ports_available` uses `SO_REUSEADDR`, so a port left in TIME_WAIT used to look free and the next plain bind raised `Address already in use`.
- `tests/test_build_script.py` runs `build.sh` for real (every option, the lock chosen per chip and Android version, the Intel notice, the translation switch). `bash -n` only checks syntax, which is how the unbound variable got through.
- One `VERSION` file and one copyright line render both Info.plists. Mac apps made for Android apps carry the manager's version, and the manager refreshes them on start (`refresh-launchers`), so an update reaches the apps it made. Release builds fail if the tag and `VERSION` differ.
- Controller errors are English with a code; the Mac app shows its own translation for known codes (it was Chinese-only before).
- `ANDROID_SUBSYSTEM_BOOT_TIMEOUT` (240 s, 480 s off Apple Silicon); a process that exits just after starting is reported.
- `.gitignore` listed `work/` twice.

## 1.0.0

First official release. See `docs/RELEASE_NOTES.md`.
