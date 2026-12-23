<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo.svg" width="128" alt="aeroandroid logo">
  </picture>
</p>

<h1 align="center">aeroandroid</h1>
<p align="center"><b>Android apps as real Mac apps, on Apple Silicon and Intel Macs.</b><br>
Double-click an <code>.apk</code>. It installs like any other Mac app, shows up in Launchpad and the Dock,<br>
and opens in its own window with nothing else on screen.</p>

---

## What you get

1. **Download an `.apk`, double-click it.** A small installer appears, installs the app into the Android subsystem and
   saves a Mac app for it in `~/Applications`. That app then opens by itself. Installing or dropping an APK in the
   manager window creates the same Mac app.
2. **Every Android app is a normal Mac app.** Own icon, own Dock tile, ⌘-Tab, ⌘-Q, Launchpad and Spotlight.
   Opening it shows only that app's window. No manager window, no emulator window. Uninstalling the Android app
   also removes the Mac app this manager created for it.
3. **Automatic memory budgeting.** New installs choose a memory budget for each Android start using your Mac's
   memory and available headroom. Set a minimum and maximum, or choose a manual budget in Settings.
4. **Shared Mac folders.** Choose a folder once and open or save its files directly from Android's system file picker.
   Android and Finder use the same files, with read-only or read/write access.
5. **SIP phone and messages.** Use your own SIP account for voice and text, with no cellular-modem fallback.
   Carrier SMS requires a gateway from your provider.
6. **Android desktop widgets.** Add an app's actual Android widgets to the Mac desktop, with live updates,
   buttons and scrolling. Android handles their original interaction.
7. **Your Mac's camera works.** When the Android Emulator lists a camera, that Mac camera is passed to Android as
   `webcam0` for both the front and back camera. macOS asks for camera permission the first time an app uses it.
8. **adb in one click.** Settings opens a Terminal with `adb` already connected to the subsystem, and shows the
   device's serial and address for your own adb or Android Studio.

Under the hood it is the official Android Emulator running the AOSP Android image for your Mac's chip, with a native Metal
window per app, plus an Android-side bridge for input, clipboard and notifications. App windows receive zlib-compressed
RGBA frames from that bridge. Android audio plays through the emulator's Mac audio output.

## Install

**Download the official macOS installer** from [aeroandroid.com](https://aeroandroid.com/#download).
The installer is a `.pkg` (this repository builds `aeroandroid-1.2.1-macOS-universal.pkg`). You do not package a release yourself.

Requires a Mac (Apple Silicon, or an Intel Mac from 2018 on), macOS 14+, the Xcode Command Line Tools
(`xcode-select --install`), about 20 GB of free disk and an internet connection. The package is small;
the Android runtime is fetched by the app after you open it, because the Android
SDK license does not allow redistribution. The pinned AOSP download is about 1.8 GB on Apple Silicon and about 1.9 GB on Intel.

A fresh default install is **Android 17, AOSP only**: no Magisk, microG, Aurora Store or other pre-installed apps.
`./build.sh --pure` selects the same edition explicitly. Optional GPL extensions require `--with-gpl`;
see [License](#license) before enabling them. The external Android runtime and JDK have their own licenses.
Reinstalling an existing full edition disables its Magisk boot override but keeps installed third-party APKs
and their data; remove unwanted apps explicitly.

1. Run `xcode-select --install` if you have not already. The app's Android setup uses Python 3 from the
   Command Line Tools.
2. Open the `.pkg`. macOS reports it as unsafe, or says it cannot verify the developer (unidentified developer).
   That warning is expected: the package is ad-hoc signed and is not notarized.
3. Allow it in **System Settings → Privacy & Security**, then open the package again and install it.
   The installer asks for an administrator password and puts **Android Subsystem** in `/Applications`.
4. Open `/Applications/Android Subsystem.app`. If macOS blocks the app the same way, allow it in
   **System Settings → Privacy & Security** as well.
5. The app downloads Android and shows a progress bar. It reads the Android SDK license on screen; Android
   components download only after you accept. The download source is chosen from your public location
   (mainland China uses a mirror; everyone else, and a failed lookup, uses the official source). You do not pick a mirror.

The app saves a Quick Boot snapshot at the end of that setup, so the first app you open starts in seconds instead of
cold booting (the snapshot takes disk space roughly equal to the selected memory budget).
A memory-budget change discards the old snapshot and requires a cold boot; app data is retained. Open Android
Subsystem once: that makes the APK installer the default app for `.apk` files. From then on, double-clicking
any APK is all it takes.

An older installer may have left a copy in `~/Applications`. Use the copy in `/Applications` from this package.

**Android 17** (API 37) is the only Android version: Google's stable `android-37.0` image (arm64 or x86_64) and emulator 37.2.13,
pinned in `scripts/runtime-lock.json` (`runtime-lock-x86_64.json` for Intel). Optional root and microG
provisioning is described in [docs/ROOT.md](docs/ROOT.md).

**Coming from Android 16?** Android 16 has been removed. Run the installer once: it installs Android 17, carries your
settings over and (in the full install) deletes the Android 16 system image to free disk space. Your Android 16 apps and data are not copied into
Android 17; they stay as a backup in `~/Library/Application Support/AndroidSubsystem/avd/` (the `MacAndroid_16_*` folders).
Delete them when you no longer need them.

### From source (optional, contributors)

Everyday installs use the package above. A source checkout is for contributors who want to inspect or customize the project;
see [`BUILD.md`](BUILD.md) for contributor flags. Examples:

```bash
./build.sh                # default: Android 17, AOSP only
./build.sh --pure         # explicitly select the same AOSP-only edition
./build.sh --mirror cn    # mainland China: GitHub via proxy, Android SDK via Tencent mirror
```

## Signing and downloads

Release builds are ad-hoc signed (free, no Apple Developer account), including the app inside the package.
The package is ad-hoc signed when `codesign` accepts it, and left unsigned when it does not. Neither case is notarized.
Gatekeeper says the package is unsafe or that it cannot verify the developer. It does not say the file is damaged.
Allow it in **System Settings → Privacy & Security**, then open it again. If macOS still blocks the installed app:

```bash
xattr -dr com.apple.quarantine "/Applications/Android Subsystem.app"
```

Mac apps the subsystem creates for your Android apps are made and signed on your own Mac, so they open without that prompt.

## How it fits together

One executable plays three roles, chosen by its `Info.plist`:

| Role | Where | What it does |
|------|-------|--------------|
| Manager | `Android Subsystem.app` | Library, files, settings, menu bar item |
| APK installer | `Android Subsystem.app/Contents/Helpers/APK Installer.app` | Owns `.apk`; installs, builds the Mac app, opens it, quits |
| Android app | `~/Applications/<App name>.app` (one per app) | Starts the subsystem if needed and shows that app's window |

| Path | Role |
|------|------|
| `macos/` | The Swift app: windows, Metal rendering, the three roles (`main.swift`, `AppMode.swift`) |
| `guest/` | Java bridge inside Android: frame transport, input method, notifications, clipboard, app icons |
| `backend/subsystem.py` | Controller: boots the emulator, installs APKs, builds the Mac apps (`install-app`) |
| `scripts/` | Build, provisioning (Magisk, microG), pre-installed apps (`preinstall.json`), logo generator |
| `assets/` | Logo in a light and a dark look (`logo.svg` switches by itself with the viewer's theme; `logo-light.svg`, `logo-dark.svg`, `logo-1024.png`) and `AppIcon.icns` |

## Intel Macs

An Intel Mac gets everything above. `build.sh` detects the chip (also in a Rosetta shell on Apple Silicon) and installs
the x86_64 emulator, system image, JDK, scrcpy and Python, each pinned by SHA-256 in `scripts/runtime-lock-x86_64.json`.
The release package contains a universal binary.

**ARM translation.** Many Android apps, and most games, ship only arm64 code. The stock x86_64 Android image cannot
run them. The default AOSP install supports apps with x86 or x86_64 code.
The optional full edition (`--with-gpl`) adds a translator:

- It is AOSP's own open-source ARM-to-x86 binary translator (`libndk_translation`, "berberis", Apache-2.0).
- Google's "Google APIs" x86_64 image contains it, so `build.sh` downloads that image (about 2 GB, once) and
  `scripts/arm_translation.py` copies out only the translator and the system properties that turn it on. None of
  Google's apps or services are installed; the image is then discarded.
- It is installed as a Magisk module, so it needs the full edition (root). After a cold boot,
  `scripts/provision-arm-translation.py` runs a real arm64 program through it and refuses to report success otherwise.
- Skip it with `./build.sh --no-arm-translation` (saves the 2 GB download and 8 GB of disk). With `--pure` or
  `--no-arm-translation`, arm64-only apps are refused with a plain explanation.
- Apps translated this way are slower than native ones. Apps with x86_64 code, and the pre-installed Fennec
  (an x86_64 build is chosen automatically), run natively.

**Not run end to end on a Mac.** I checked the pieces against Google's real Android 17 image and booted
the result in an emulator: the translator files and the 14 properties were identical to Google's image, root and
the module installed, and Android listed `arm64-v8a`. The emulator available to me has no hardware acceleration, so an
arm64 program crashed inside the translator there, exactly as on Google's own image; only a Mac can show it running.
On an Intel Mac, the first run prints a notice, and Settings → Check runtime environment lists the CPU types.

## Restricted networks (for example mainland China)

Google's download servers are slow or unreachable in some countries, which would make the install fail.
The app, and `./build.sh` with its default `--mirror auto`, look up this computer's public country code
and choose the source. Mainland China uses the mirrors below. Every other country uses the official source.
If the lookup fails, the official source is used. You are not asked to pick a mirror.
`./build.sh --mirror cn` still forces the mirrors.

| Source | Where it goes instead |
|--------|-----------------------|
| Android SDK, emulator, system images (including the translator image) | `mirrors.cloud.tencent.com/AndroidSDK` (`SDK_MIRROR`) |
| GitHub releases (Magisk, Vector, microG, JDK, scrcpy, Python) | a GitHub proxy (`GH_MIRROR`) |
| Pre-installed apps (F-Droid) | Tsinghua and NJU F-Droid mirrors (`FDROID_MIRROR`) |

A mirror only changes where the bytes come from: every pinned archive is checked against its SHA-256, and the official
address is tried as a fallback, so a bad mirror cannot slip in a different archive. The SDK catalog XML is downloaded
to read the license and is not itself a pinned archive. Set the three variables to point
anywhere else in the world. Mirrors that serve identical files were checked for the Android SDK and F-Droid.

## Gaming

- **Controllers.** Plug in or pair an Xbox, PlayStation, Switch Pro or MFi controller. The window you are playing in
  sends it to Android as a gamepad: buttons as gamepad keys, sticks, triggers and the D-pad as joystick axes.
  Settings → Game controller lets you remap each button or switch controller input off. Games that read the input
  event see a gamepad; a game that lists connected input devices at startup may not, because Android here has no
  real controller hardware.
- **Graphics.** Android runs on the Mac hypervisor and renders with the Mac's GPU: "Automatic" already picks it,
  and Settings → Graphics acceleration can force it. New installs default to a 60 FPS cap; 15, 30 and 60 can be
  selected in Settings. A saved FPS value from an older install is kept until you change it.
- **Frame transport.** Each app window reads an Android virtual display, compresses the RGBA frame with zlib when
  that is smaller, and sends it over the local graphics connection. The Mac checks the compressed size and checksum
  before drawing. An older bridge that does not offer compression still receives raw RGBA frames.
- **Limits.** Frames still cross from Android to the Mac as pixels, after a GPU readback. 60 FPS is a cap, not a
  promise for every game. Cross-VM zero-copy and hardware video encoding are not in this version. The guest
  window is drawn at the Mac window's point size, with the longest side capped at 1280, so a Retina display does
  not multiply the pixel traffic.

## Pre-installed apps

The default installation does not pre-install third-party apps. In the optional full edition (`--with-gpl`),
microG (Services, Companion, GSFProxy) is provisioned by `scripts/provision-microg.py`. Aurora Store and Fennec
come from `scripts/preinstall.json`, pinned by APK and signing-certificate SHA-256; nothing unpinned is installed.
Add more with `python3 scripts/preinstall-apps.py --pin <https APK url>` and paste the printed entry.

microG is an open-source compatibility layer, not Google Play services: a successful install does not guarantee
that every Google API, Play Integrity or banking app works. See [docs/MICROG.md](docs/MICROG.md).

## Desktop widgets

Start Android, open **Widgets** in the Mac manager, choose an installed widget and select **Add to desktop**.
Complete Android's normal permission/configuration screens. Each widget then runs in its own desktop window;
drag the title bar to move it, resize the window, and click or scroll its original Android controls.
Positions, sizes and widget IDs are saved. Closing the manager window leaves the widgets running; quitting the
manager or stopping Android suspends them until you reopen the manager and start Android.

The host uses real Android AppWidget views. A button that opens an app temporarily raises that surface;
**Back** returns through the app's Android navigation before the window settles onto the desktop again.
Only apps that provide home-screen widgets appear. These are aeroandroid desktop windows, not Apple's WidgetKit
gallery, and provider-specific compatibility still needs testing. See [docs/WIDGETS.md](docs/WIDGETS.md).

## Phone and messages over SIP

The bridge includes **SIP Phone**, **SIP Messages** and local account settings. Open **Mac Bridge → SIP account**,
enter your provider's details, and connect. The client uses TCP or verified TLS signaling and G.711 RTP audio;
account passwords are encrypted with Android Keystore. The bridge install selects the SIP client for the Android
Phone and SMS roles where available; Phone and Messages also include default-app selection buttons.

Messages use **SIP MESSAGE**. A provider SMS gateway is needed to reach ordinary mobile numbers; voice service
alone does not imply SMS support. No third-party SIP dependency is added. Current scope is one call, text messages
and a compatible provider: no MMS, video, ICE, SRTP or emergency calling. TLS protects signaling, not RTP media.
Call audio uses the emulator's Mac microphone and speaker path. Real provider acceptance is still required.
See [docs/SIP.md](docs/SIP.md) for setup and limits.

## Shared storage

Open **Files → Shared Mac folders**, add the folders you want to use, then choose **Connect to Android**.
In an Android app's Open or Save dialog, choose **Mac · <folder name>**. Reads, edits and new files go directly
to that Mac folder, without manual import/export or a synchronized copy. Finder opens the same files.
Sharing restores automatically when Android starts. Each folder can be read-only or read/write; **Stop sharing**
revokes access and leaves the files intact.

Apps must support Android's system document picker. This does not mount Android's private app data in Finder or
make Mac folders appear at raw `/sdcard` paths. Refresh/reopen the Android picker to see external Finder changes.
The existing import/export folder remains available for older apps. See [docs/STORAGE.md](docs/STORAGE.md).

## adb

Open **Settings → ADB (for developers)** and choose **Open Terminal with adb**. Terminal opens with the
subsystem's own `adb` already pointed at it, so `adb shell`, `adb install app.apk` and `adb logcat` work as typed.
Android is started if it is stopped. **Copy adb command** gives the full command for scripts.

The same section shows the device's serial and local address (for example `emulator-5580 · 127.0.0.1:5581`).
Your own adb and Android Studio list the subsystem as that serial by themselves; `adb connect` with the address
is the fallback. Use one adb version: a different one restarts the adb server and can interrupt open Android
windows. See [docs/ADB.md](docs/ADB.md).

## Memory management

New installations use **Automatic** memory mode with a 2 GB minimum and an 8 GB maximum. At each start,
aeroandroid chooses a budget within those bounds using the Mac's physical memory and available memory,
reserving headroom for macOS and other apps before applying your configured minimum. That minimum wins under
pressure, so an unusually high floor can still cause swapping. If host measurements are unavailable, it uses the minimum.
Settings shows the current allocation and next-start estimate; the estimate can change as other Mac apps use memory.

In **Settings → Runtime**, choose Automatic and adjust its bounds, or select Manual for a fixed budget.
Stop Android before saving runtime settings. Existing installs with an explicit memory setting keep that value
in Manual mode; select Automatic to opt in. Switching modes keeps the saved manual budget.

This is adaptive allocation **at startup**, not live VM memory resizing or ballooning. The Android Emulator's
RAM size stays fixed until it stops. If the selected size changes, aeroandroid updates the AVD and removes its
incompatible Quick Boot snapshots; it preserves Android apps and user data. Stop the subsystem from the menu
bar to release its memory. Closing an app window alone keeps Android and background services running.
See [docs/MEMORY.md](docs/MEMORY.md) for configuration and validation details.

## Known limits

- macOS 14+ on Apple Silicon or Intel. Android 17, AOSP. Optional root, microG and Intel ARM translation still need Mac hardware acceptance.
- Memory is recalculated when Android starts; a running VM does not resize as workload changes.
- Camera: the Mac camera is passed to the emulator as `webcam0` for both the front and back camera when the
  emulator lists that camera. macOS asks for camera permission the first time. If no camera is listed, Android
  camera apps do not see a Mac camera.
- Several `.apk` files opened together are installed as one split-APK set.
- No Google Play Store, Chrome or proprietary DroidGuard is bundled.
- App windows use compressed pixel frames. There is no cross-VM shared GPU memory and no hardware video encoder
  in this version.

## Optional components

`./build.sh --with-gpl` explicitly enables the existing full edition: Magisk root, microG, Aurora Store,
Fennec and, on Intel, ARM translation. It downloads GPL-licensed components that retain their upstream terms.
These extensions are skipped by default, including their archives in a fresh download cache.
The `microg-spoof/` module and Magisk's `host_patch.sh` are fetched from upstream and are not tracked here.

## License

Original aeroandroid code remains **Apache-2.0, Copyright 2026 daniel.ye**. See [`LICENSE`](LICENSE),
[`NOTICE`](NOTICE) and [`docs/LICENSING.md`](docs/LICENSING.md). No new third-party dependency is needed for
automatic memory management or for zlib frame compression.

AOSP-only means no optional root or GPL app extensions; it does **not** mean a GPL-free runtime.
Android includes the GPL Linux kernel, and the existing Temurin JDK is GPL-2.0 with the Classpath Exception.
These are separate upstream components downloaded onto your Mac, not relicensed as Apache-2.0.
The installer package does not bundle the downloaded Android runtime.
