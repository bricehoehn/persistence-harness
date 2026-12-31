# Persistence Harness on Mac

This version adds a Mac app to the Windows project. Both use the same run manager, prompts, messages, history and context handling. Windows users can keep the [Windows installer](https://github.com/bricehoehn/persistence-harness/releases/latest).

## Install on an Apple Silicon Mac

Use macOS 14 or later. When the [release page](https://github.com/bricehoehn/persistence-harness/releases) lists a file ending in `-arm64.dmg`, download that image and its matching `.sha256` file. Check the download in Terminal with `shasum -a 256 -c` followed by the checksum filename in the download folder. Stop if the check fails.

The free build has a local signature and no Apple notarization. macOS may block the downloaded app. You can build the same release from source below. No security settings need to change.

Before replacing an existing copy, stop your runs and quit the app. Keep a backup of the old app and data. Open the disk image and drag **Persistence Harness** to Applications, then launch it from there.

## Build the Mac app from source

This option requires Apple's Command Line Tools and an internet connection.

1. Open Terminal. If you do not have the Command Line Tools, enter `xcode-select --install` and finish Apple's installation first.
2. Paste this block into Terminal after the release is published. It builds that release in a new folder. It verifies the downloaded runtime and dependencies against the checksums in the project.

```bash
(
  set -e
  source_dir=$(mktemp -d)
  git clone --depth 1 --branch v1.3.0 https://github.com/bricehoehn/persistence-harness "$source_dir"
  cd "$source_dir"
  bash macos/build-local.sh
)
```

3. Before replacing an older copy, stop your runs and quit the app. Keep the old app and a backup of your data until you have checked the new one.
4. Finder opens the new folder in Downloads. Open the disk image and drag **Persistence Harness** to Applications. Open it from Applications.

## Updates

The app built here checks the latest published GitHub release once a day while
open. Use the **Persistence Harness** menu to turn **Automatically Check for
Updates** on or off, or choose **Check for Updates…** at any time. When a newer
release is available, **Open Mac Update Guide** opens that version’s instructions.
Download the new disk image or build the new version on your Mac. Replace the app manually. Update notices
never download or install software.

If your older copy has no update menu, build this version once to get notices.
The preview uses separate data and does not check for updates.

## First setup

Use a local OpenAI-compatible model server that supports streaming and tool calls. Enter its local address, exact model ID and context size. Setup downloads about 1.34 GB for memory search. The Windows model installer, cloud sign-in and Windows maintenance tools are unavailable on Mac.

### Changing the context size

In Run Management, open a new or stopped run. Choose 32K (32,768), 64K (65,536), 128K (131,072) or Other size. Changing the size keeps the run and its history. The new budget applies on the next start. A smaller window may require a context handover. Existing runs keep their previous size until you change it.

Check server reads the selected local model's reported limits. The training limit describes the model. The loaded size describes the room available for one request. Some servers omit one or both. If you run llama.cpp yourself, configure the launcher to supply enough space per request. For example, one slot with `--ctx-size 65536 --parallel 1` gives a target of 64K. Reload in that launcher and check again. A change in the harness alone cannot increase the server's allocation.

Resize and restart server is available only for a verified single-slot Harness launch service with an explicit context argument, after stopping all runs. Wait for loading to finish and check the reported size again. A menu bar app keeps control of its own server. Cache estimates use the local GGUF header and cache precision when available. Allow additional memory for weights, working buffers, other applications and any virtual computer.

For the optional Debian computer, select it during setup. It needs macOS 15 or later, Apple Command Line Tools, at least 14 GiB of free space and additional downloads. The disk can grow as you use it. The guest uses QEMU with Apple hardware acceleration.

The first run is stopped. **Run Management** has Runs, Prompts, Templates and Models. Choose **Own computer** when creating a run to see **Screen** beside **Messages**. Closing the window leaves active runs alone. Use **Stop** to stop a run. If the window loses its connection, choose **View → Reconnect to Harness** and check the status before retrying a command.

The regular Mac app stores runs and settings under `~/Library/Application Support/Persistence Harness`. The preview has separate storage. The app leaves older developer layouts alone. The Mac and Windows installations do not synchronize personal files.

See [Release instructions](RELEASING.md) for the two installer builds and their separate update channels.
