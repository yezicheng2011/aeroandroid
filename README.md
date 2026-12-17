<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo-light.svg">
    <img src="assets/logo.svg" width="128" alt="aeroandroid logo">
  </picture>
</p>

<h1 align="center">aeroandroid</h1>

<p align="center">
  Run Android apps in their own windows on Apple Silicon and Intel Macs.<br>
  <a href="https://aeroandroid.com/#download"><b>Download for macOS</b></a> ·
  <a href="#first-launch-offline">Offline setup</a> ·
  <a href="BUILD.md">Build from source</a>
</p>

Double-click an APK in Finder. aeroandroid installs it in Android and creates a launcher in
`~/Applications`. Open it from Spotlight, keep it in the Dock, or switch to it with **⌘Tab**.
Each app gets its own window. All your apps share one Android 17 virtual device.

## Install

You’ll need macOS 14 or later, an Apple Silicon Mac or an Intel Mac from 2018 or later,
and about 20 GB of free space. The default installation runs Android 17 (API 37) from the
Android Open Source Project (AOSP). It comes without Google Play Store or Google Play services.

1. Install the Xcode Command Line Tools by running `xcode-select --install` in Terminal.
   The installer uses the Python 3 interpreter they provide.
2. Download the [macOS package](https://aeroandroid.com/#download) and open it. The app uses
   ad-hoc signing and the package is unnotarized. If macOS blocks the installer, confirm the
   source and use **System Settings → Privacy & Security → Open Anyway**.
3. Open **Android Subsystem** in `/Applications`. Use this copy if you also have an older
   installation in `~/Applications`.
4. Choose **Continue Online** and review the Android SDK license. After you accept, the app
   downloads about 1.8 GB, verifies the archives and sets up Android. The first boot can take
   a few minutes while the emulator prepares a Quick Boot snapshot.
5. Double-click an APK or choose **Install APK…** with **⌘I**. Select multiple files together
   only when they’re parts of the same split APK. Install unrelated apps separately.

Closing an app window leaves Android running. To release its memory, choose **Stop subsystem**
from the menu bar.

## First launch offline

The Mac installer and Android runtime are separate downloads. To set up a disconnected Mac,
prepare a personal copy of the runtime on an online Mac with the **same processor architecture**.
Use a checkout matching the app build. The steps below require a build that includes
**Choose Offline Runtime…**.

1. From the repository root on the connected Mac, run both commands.

   ```bash
   python3 scripts/install-runtime.py download --cache "$PWD/runtime-cache"
   python3 scripts/install-runtime.py verify --cache "$PWD/runtime-cache"
   ```

2. Wait for **Offline runtime verified**. The check reads the local archive hashes, SDK package
   records and license. If it finds missing or damaged files, run both commands again.
   The downloader reuses archives that pass verification.
3. Copy the entire `runtime-cache` folder and the macOS package to the target Mac. Make sure
   the Command Line Tools are already installed there.
4. Install the package, open **Android Subsystem** and choose **Choose Offline Runtime…**.
   Select the top-level `runtime-cache` folder, review the license and click **Accept and install**.

The offline installer checks the folder locally. If verification fails, you can select another
folder or retry after replacing the affected files. The [SDK redistribution terms](docs/LICENSING.md)
explain why the public package excludes these archives.

## Use Android on your Mac

| Task | Where to start |
| --- | --- |
| Find an app | Search **Library** by name or Android package. Choose **Open** to launch it or **Show** to bring its window forward. |
| Share files | In **Files → Shared Mac folders**, add a folder and choose **Connect to Android**. Select **Mac · folder name** in Android’s file picker. [Storage guide](docs/STORAGE.md) |
| Add a desktop widget | Start Android, open **Widgets**, choose a provider and size, then click **Add to desktop**. Keep the manager and Android running for live updates. [Widget guide](docs/WIDGETS.md) |
| Adjust memory | Stop Android and open **Settings → Memory**. Automatic mode chooses 2–8 GB at startup by default. Manual mode uses a fixed budget. [Memory guide](docs/MEMORY.md) |
| Use a controller | Connect a gamepad and open **Settings → Game controller** to remap buttons. Some games require hardware the emulator cannot expose. |
| Use the camera | Grant macOS camera access when prompted. Android uses the same Mac camera for front and rear views. |
| Make SIP calls | Enter your provider details in **Mac Bridge → SIP account**. SMS requires a provider gateway. Emergency calling is unsupported. [SIP guide](docs/SIP.md) |
| Run adb | Choose **Settings → ADB (for developers) → Open Terminal with adb**. The terminal targets the subsystem automatically. [ADB guide](docs/ADB.md) |

**Shared folders expose the original files.** Choose read-only access to prevent edits from Android.
Stopping a share revokes access and keeps your files on the Mac. For apps that bypass the system
file picker, use the import and export controls in **Files**.

## Compatibility and troubleshooting

- **An APK won’t run on Intel.** The default Intel image supports x86 and x86_64 native code.
  ARM-only apps need the optional translator, which still needs end-to-end testing on Intel Macs.
- **An app requires Google services.** The optional microG installation supports some Google APIs.
  Compatibility varies, especially for banking apps and Play Integrity checks. [microG guide](docs/MICROG.md)
- **Downloads stall.** Online setup uses a public country lookup to select a mirror in mainland China.
  Elsewhere, or if the lookup fails, it uses the official source. Source builds can select a mirror
  explicitly. [Download options](BUILD.md)
- **Startup is slow after changing memory.** A new memory allocation invalidates the previous
  Quick Boot snapshot. Android keeps your apps and data and performs a cold boot.
- **Upgrading from Android 16.** Android 17 uses a separate virtual device. Your settings carry over.
  The old apps and data stay in the `MacAndroid_16_*` folders under
  `~/Library/Application Support/AndroidSubsystem/avd/`. Keep those backups until you’ve recovered
  anything you need.
- **Something else went wrong.** Open **Settings → Diagnostics**, run **Check environment** and
  review **Open logs folder** for details.

## Build and contribute

Install [Rust with Cargo](https://rustup.rs/) and the Xcode Command Line Tools on your Mac. Run these commands from the repository root. The second command downloads dependencies,
builds the app and installs it in `~/Applications`.

```bash
./build.sh --check
./build.sh --pure
```

The default build matches `--pure`. The optional `--with-gpl` edition adds Magisk root, microG,
Aurora Store, Fennec and Intel ARM translation. Reinstalling the default edition disables the
Magisk boot override and preserves previously installed apps and data. [Build guide](BUILD.md) · [Root setup](docs/ROOT.md)

| Directory | What it does |
| --- | --- |
| `macos/Sources/AndroidSubsystem/` | SwiftUI manager, app launchers, desktop widgets and Metal rendering |
| `rust/` | Rust static library that checks packet lengths and decodes Android frame headers |
| `macos/Sources/AeroGraphics/` | C interface linking the Rust library to Swift |
| `guest/` | Java bridge for Android displays, input, clipboard, notifications and storage |
| `backend/` | Python controller for the emulator, APK installation, launchers and shared folders |
| `scripts/` | Builds, runtime version pins, verification and installation |
| `assets/` | App icon and [Light](assets/logo-light.svg), [Dark](assets/logo-dark.svg), [Sunset](assets/logo-sunset.svg) and [Graphite](assets/logo-graphite.svg) logos |

### Rust migration

The graphics protocol is the first component ported to Rust. Swift still handles window management
and Metal rendering, Python manages the emulator and installer, and Java runs inside Android.
The packaged app links Rust statically, so end users only need the regular installation prerequisites.

Run the Rust checks on Linux or macOS. For a standalone Swift build on macOS, build the archive first.

```bash
cargo test --locked --manifest-path rust/Cargo.toml
bash scripts/build-rust.sh
swift build --package-path macos -Xlinker "$PWD/work/libaero_graphics.a"
```

For universal releases, install both targets with `rustup target add aarch64-apple-darwin x86_64-apple-darwin`
before running the universal build.

Start with the [contribution guide](CONTRIBUTING.md). The [validation record](docs/VALIDATION.md)
covers automated checks and the [Mac acceptance checklist](docs/ACCEPTANCE.md) covers hardware testing.

## License

Copyright 2026 daniel.ye. Original aeroandroid code is licensed under [Apache 2.0](LICENSE).
The Android SDK, Linux kernel, Temurin JDK and optional extensions retain their upstream licenses.
See [NOTICE](NOTICE) and the [licensing guide](docs/LICENSING.md) for attribution and distribution terms.
