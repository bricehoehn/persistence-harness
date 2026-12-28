# Persistence Harness on Apple Silicon

## Install and run

1. On macOS 14 or later, open the release DMG and drag **Persistence Harness** to Applications. Check its version in Finder. The **Preview** build uses a separate name, storage folder, service and port. It has no public update feed.
2. Supply your own local OpenAI-compatible model server with streaming and tool calls. Enter its address in the form `http://127.0.0.1:8080/v1`, the exact model ID and its actual context size. The displayed address is an example. The server must be available when you use the model.
3. Read the setup terms, privacy notice and licences before deciding whether to install. Setup fetches about 1.34 GB of pinned memory-search files. The app includes its own Python runtime. It does not include a language model, a private server profile, previous runs or keys.
4. If you want a VM, select the optional Debian computer during initial setup. Allow at least 14 GiB free, macOS 15 or later and Apple Command Line Tools. This downloads QEMU and Debian. The base disk can grow over time. Choose **Own computer** when creating a run for the **Screen** tab beside **Messages**.
5. Open **Run Management** to review the selected run. The first run is stopped with Own computer off. Only press **Start** when you want it to run. **Quit** closes the window. Use the original stop controls to stop the run. If the connection expires, choose **View → Reconnect to Harness** or press ⌘R and check the current status.

This build shares the Windows run manager and harness. The Windows engine installer, cloud sign-in and Windows-specific maintenance functions are unavailable on Mac. The Windows setup sections of the bundled guide refer to the Windows installer. The Mac setup currently offers the optional computer at first install only.

## Storage and upgrades

The release uses `~/Library/Application Support/Persistence Harness`. The preview uses `~/Library/Application Support/Harness Preview`. Versions have separate runtime directories. The run registry, model selection, backups, memory search files and virtual disks stay outside them. Existing developer installations use a different directory layout. The packaged app refuses to take over those installations. Preserve the original app and data until a migration has been tested.

A single-use ticket opens the shared managed viewer over loopback with a same-account check. The normal Mac service listens on port 8771 and the test service uses 8772. The user-session job stays independent of the WebKit window. A newer version asks the old service to yield only when no run, startup or VM is active. If it stays busy, the original service continues. Reconnect after it is idle to load the new runtime.

A public Mac build can check for updates from the application menu using [Sparkle](https://sparkle-project.org/documentation/publishing/). The Windows launcher continues to use its signed Windows update manifest. Build instructions are in [the release guide](RELEASING.md).

## Guest and component notes

QEMU runs an arm64 guest using Hypervisor.framework. The installer checks the QEMU packages against `macos/qemu.json` and the Debian 13.8 arm64 DVD against the SHA-512 value in `macos/provision.py`. The guest installation runs offline. The supervisor and egress proxy retain the original network switch, reboot controls and rate limits. The guest gets a per-run disk. The guest and proxy have separate sandbox profiles.

The runtime inputs and hashes are listed in `macos/dependencies.json`. The Python licence is under `python/lib/python3.13`. Package metadata and included licences are under `site-packages`. The public build includes Sparkle's licence in Resources. The QEMU setup copies available notices to `machine/qemu/notices`. See the bundled licences for common components.

## Development and attribution

For an already configured developer installation only, `bash macos/build.sh "/absolute/unused/Persistence Harness.app"` builds a window without bundling Python. The release process builds the full app.

The Apple Silicon port is based on bricehoehn/persistence-harness main 4dc1f2d. Portions of techy702’s pull request 2, commit f58552c, were adapted under the repository’s Apache 2.0 license. They include the Unix branches of harness/cloud_day.py, health.py, place.py, power.py, server.py, unix_runtime.py, ui/life.py and scripts/emergency_runner.py. Additional changes use Darwin process creation times, observed identities, psutil and the atomic RENAME_EXCL filesystem operation.
