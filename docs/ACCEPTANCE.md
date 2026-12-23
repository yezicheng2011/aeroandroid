# M5 Acceptance Checklist

This currently needs to be completed on the user's M5. Confirm the build and basic display first — don't use a large game as the first test.

For a full install, run `Build.command` first (use `Migrate-to-AOSP.command` if you have the earlier Google-image version), then run `Graphics-Acceptance.command`. To troubleshoot graphics alone, use `Graphics-Install.command`, which skips root and microG. The automated results and actual-pixel PNGs of the two apps are saved under `acceptance/<date-time>` in the local run directory. The automated report contains no authentication token. The two native windows opened afterwards need a manual check of the actual picture and interaction; the existence of the PNGs does not replace Metal acceptance. When checking pure AOSP / microG, also complete the [microG self-check](MICROG.md).

1. Double-click Install.command and note any Swift / Metal compile errors. On success the app should be in ~/Applications.
2. On the Settings page, click "Check runtime environment" and confirm that Apple Silicon, hardware acceleration, the Android 17 image for your chip (ARM64 or x86_64) and ADB are all available.
3. Click Start; once startup completes, the app library should show app labels and icons.
4. Open Android Settings (com.android.settings) and confirm it is displayed inside a native Mac window. It should belong to the Android Subsystem process, not a scrcpy window.
5. Open a second Android app and move and resize both windows at the same time. Changing one window must not change the other's content.
6. Check colours: red, blue and transparent areas must not have swapped channels; text and UI must not be flipped upside down.
7. Click buttons and scroll lists in each window. Input must only affect the target display.
8. In a text field, test English and Chinese input methods, Backspace, Return, arrow keys and Cmd+A / C / V. Check that text still goes to the right app after switching focus.
9. Minimize one window and confirm the other keeps responding; after restoring, the picture should reappear.
10. Close one window and confirm the other stays. Reopen the closed app; its saved data must not be lost.
11. Install an ARM64 / Java APK, refresh the app library and open it. For split APKs, select all parts in a single file selection.
12. Import a file, find it in Android's Download/MacBridge, then export it back to the Mac. Verify that a file with the same name is not silently overwritten.
13. Optional: in Android Mac Bridge, open the notification access settings and allow listening, then enable notifications on the Mac Settings page. Trigger a notification and click it to open the corresponding app.
14. Stop the subsystem and confirm all windows close; after restarting, app data in the new AOSP environment should still be there.
15. Open microG settings and check Self-Check, then rerun `provision-microg.py --verify-only`; check that Magisk / Vector still work after a cold boot. Device registration, push messaging and Google accounts are optional per user needs and are not conditions for passing graphics or the basic install.
16. After migration, memory stays at the original setting; the new AVD does not contain the old Google Play / Chrome. Old userdata stays in a separate backup location and is not automatically merged into the new system.

Known items that still need a Mac hardware check: camera and microphone on a real device, SIP provider audio, Intel ARM translation, and compatibility with all apps. Cross-VM zero-copy is not implemented. Each Android app is its own Mac `.app` with its own Dock tile and process.

## Collecting diagnostics

In Terminal, go to the project directory and run:

```bash
"$HOME/Library/Application Support/AndroidSubsystem/runtime/python/bin/python3" scripts/collect-diagnostics.py
```

The report is saved to AndroidSubsystem-Diagnostics.json on the Desktop and is not uploaded automatically. It includes runtime checks, app process information and limited logs, and may contain local paths and app names; it does not include the surface-token.

If the install step fails, keep the Terminal output of Install.command. If a graphics window is black, first check surface-bridge.log for VirtualDisplay / InputManager / permission errors.

## Live shared folders

- Add a Mac folder and connect it to Android. Open a file from **Mac · <folder>** in an Android editor,
  save a change, and verify Finder sees the same bytes. Test seeking in a file larger than the bridge chunk size.
- Create, rename and delete a file; create a nested folder with Unicode names and test a directory with more than 256 entries.
- Share a folder read-only and confirm Android cannot alter it. Revoke an open root and confirm subsequent reads/writes fail.
- Replace an open file in Finder; confirm Android cannot overwrite the replacement through its old descriptor.
- Stop and restart Android, including Quick Boot, and verify the same roots reconnect without duplicate files.
- Confirm a folder with blocked macOS privacy permissions reports an error, and no symlink escapes the selected root.

## SIP phone and messages

- Configure a test account locally; check TLS hostname validation and registration. No secrets belong in an issue or PR.
- Select the Phone and SMS roles, then open Android `tel:` and `smsto:` intents and confirm SIP activities handle them.
- Check incoming and outgoing calls, two-way microphone/speaker audio, mute, answer/reject and hangup.
- Check Unicode SIP MESSAGE send/receive and provider rejection; distinguish acceptance from a carrier delivery receipt.
- Disconnect/reconnect and stop/restart Android. Verify account credentials survive an in-place bridge upgrade.
- Confirm SIP Phone and SIP Messages never silently use the emulator's cellular modem. Test provider NAT compatibility separately.

## Desktop widgets

- Follow `tests/widget_probe/README.md`: cancel bind/config, add two independent instances, update counters,
  resize, scroll a collection, verify item extras, and navigate the two-screen Activity stack back to the widget.
- Confirm widget windows sit on the desktop, remain while the manager main window is closed, save positions,
  and restore after restarting the manager/Android. Test multiple monitors, display removal and Spaces.
- Focus or resize a widget during a permission/configuration screen; it must not relaunch the host or bounce sizes.
- Open another app from a widget: the exact deep link and state must survive foreground promotion and Back.
- Reconfigure and cancel an existing widget, rapidly hide/show it, uninstall its provider, and verify other instances
  keep receiving updates. Test the third-party widgets you actually need; do not infer universal support from the probe.
