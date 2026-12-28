# Persistence Harness on Mac

This version adds a Mac app to the Windows project. Both use the same run manager, prompts, messages, history and context handling. Windows users can keep the [Windows installer](https://github.com/bricehoehn/persistence-harness/releases/latest).

## Build the Mac app

Use an Apple Silicon Mac running macOS 14 or later. This is a local build. There is no signed and notarized Mac download yet. You need Apple's Command Line Tools and an internet connection. No Windows software or administrator access is needed to run the harness.

1. Open Terminal. If you do not have the Command Line Tools, enter `xcode-select --install` and finish Apple's installation first.
2. Paste this block into Terminal. It downloads the source into a fresh folder and builds the app on your Mac. It verifies the downloaded runtime and dependencies against the checksums in the project.

```bash
(
  set -e
  source_dir=$(mktemp -d)
  git clone --depth 1 --branch main https://github.com/bricehoehn/persistence-harness "$source_dir"
  cd "$source_dir"
  bash macos/build-local.sh
)
```

3. Finder opens the new folder in Downloads. Open the disk image and drag **Persistence Harness** to Applications. Keep a backup before replacing an older app. Open it from Applications.
4. For a future update, repeat these steps after stopping your runs and quitting the app. A local build does not update automatically. Keep the old app until you have checked the new one.

## Updates

The public Mac app checks the same GitHub release as the Windows app. Use
**Persistence Harness** to turn **Automatically Check for Updates** on or off
or choose **Check for Updates…**. Installation still asks for your approval.

An existing local build needs one manual upgrade to a public build to enable
these controls. Stop your runs, quit the app, and keep a backup of the old app
and data before replacing the app. The preview uses separate data.

## First setup

Use a local OpenAI-compatible model server that supports streaming and tool calls. Enter its local address, exact model ID and context size. Setup downloads about 1.34 GB for memory search. The Windows model installer, cloud sign-in and Windows maintenance tools are unavailable on Mac.

For the optional Debian computer, select it during setup. It needs macOS 15 or later, Apple Command Line Tools, at least 14 GiB of free space and additional downloads. The disk can grow as you use it. The guest uses QEMU with Apple hardware acceleration.

The first run is stopped. **Run Management** has Runs, Prompts, Templates and Models. Choose **Own computer** when creating a run to see **Screen** beside **Messages**. Closing the window leaves active runs alone. Use **Stop** to stop a run. If the window loses its connection, choose **View → Reconnect to Harness** and check the status before retrying a command.

The regular Mac app stores runs and settings under `~/Library/Application Support/Persistence Harness`. The preview has separate storage. The app leaves older developer layouts alone. The Mac and Windows installations do not synchronize personal files.

See [Release instructions](RELEASING.md) for the two installer builds and their separate update channels.
