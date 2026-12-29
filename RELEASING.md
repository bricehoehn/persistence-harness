# One repository, two installers

Build both platforms from the same reviewed Git commit. Set the version in `app/product.json`, `macos/Info.plist` and the helper guide. Increment the numeric Mac bundle version on each public release. Preserve both platforms' existing update keys. Keep private keys and the personal-information scan list outside Git.

## Before packaging

Use a clean publisher checkout and the project's normal approved Git identity. Check the complete repository with the publisher's own scan list. Run the following from the source root with Python 3.13, the project dependencies and Node installed. The Mac tests run on Apple Silicon.

```sh
python -B app/release/check_personal.py --terms "$PRIVATE_LIST" --repository .
python -B tests/release_tree.py
python -B -m unittest discover -s tests -p windows_vm.py
python -B -m unittest discover -s tests -p repair.py
python -B -m unittest discover -s tests -p folder_dialog.py
PYTHONPATH=. python -B tests/macos_vm.py
PYTHONPATH=. python -B tests/mac_host.py
PYTHONPATH=. python -B tests/mac_update.py
node tests/folded.mjs
node tests/mac_connection.mjs
swiftc -parse-as-library macos/Onboarding.swift tests/mac_setup.swift -o "$TMPDIR/harness-setup-check"
"$TMPDIR/harness-setup-check"
swiftc -parse-as-library macos/LocalUpdates.swift tests/mac_notices.swift -o "$TMPDIR/harness-notices-check"
"$TMPDIR/harness-notices-check"
```

The repository scan includes old public commits. Review every finding before pushing. The original public commit `513a71b` contains a dated observation in a comment in `harness/local_client.py` on lines 833–834. It can trigger the dated-note rule even when the current tree is clean. Record the disposition of that historical finding separately. The installer checks operate on the files being distributed.

## Mac

Keep the tag in `MACOS.md` aligned with the version. The standard release uses
free builds on both systems. No paid publisher certificate is required.

Run this in the clean release checkout on the PC with the private scan list.

```powershell
python -B -m macos.release --scan-source --terms $PrivateList
```

Compare the printed Git revision with the Mac checkout. Pass the second
value, the SHA-256 digest of the scanned source files, as `SCANNED_SOURCE`.
The builder matches it before packaging. Alternatively, give the Mac builder
`--terms "$PRIVATE_LIST"` when the private scan list is already on the Mac.

```sh
python -B -m macos.release --public --unsigned --out "$MAC_OUT" --cache "$CACHE" --scanned-source "$SCANNED_SOURCE"
```

Verify the disk image, checksum, mounted app and release notices before
distribution. This build uses ad hoc signing and manual upgrades. State that
it has no Apple notarization and offer the tagged source as an alternative.

Build with `bash macos/build-local.sh "$SOURCE_OUT" "$CACHE"` on an Apple
Silicon Mac. Verify the mounted app with `tests/mac_package.py` and check
new release notices. The `-SOURCE` image is for the Mac that built it.
Test the guide link against the tagged source before announcing availability.

Use Apple Command Line Tools. Keep the download cache and output outside the checkout. Each output path must be new.

```sh
python -B -m macos.release --cache "$CACHE" --out "$TEST_OUT"
```

Mount the LOCAL-TEST image, then run `python -B tests/mac_package.py "/Volumes/Persistence Harness Preview/Persistence Harness Preview.app"`. The test uses a temporary profile and an offline model entry. It checks consent refusal, assembly, the stopped run, all four management tabs and reopening. It does not exercise real model calls or an installed guest.

For an approved local upgrade rehearsal, `--local-install` builds a LOCAL-UPGRADE-TEST image under the regular app name. It shares the regular profile and has no public update feed. Preserve a verified rollback copy first. Never publish either local image. Test the mounted regular app with the same package check.

Only for an optional notarized build with Sparkle, use a Developer ID Application identity, an [Apple notarization profile](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution) and the public key paired with the [Sparkle signing key](https://sparkle-project.org/documentation/publishing/). The builder checks the public key against the signing account.

```sh
python -B -m macos.release --public --out "$MAC_OUT" --cache "$CACHE" \
  --identity "$DEVELOPER_ID" --notary-profile "$NOTARY_PROFILE" \
  --update-public-key "$SPARKLE_PUBLIC_KEY" --terms "$PRIVATE_LIST"
```

Verify Gatekeeper, the stapled image, the mounted app, the update feed and a real upgrade. Review all component notices and redistribution obligations before distribution. Keep local test builds off the release page.

## Windows

The Windows VM checks use simulated processes. Before publishing a Windows installer, test the optional computer on Windows 11 using an affected Intel PC and an AMD PC. Check the trial, Debian installation, first boot, normal start and shutdown. Use disposable profiles and keep existing runs separate.

Use the pinned runtime downloads, WebView2 and Inno Setup. The standard installer is unsigned and Windows may show “Unknown publisher”. For optional Authenticode signing, replace `--unsigned` with `--sign $SignCommand` containing the literal placeholder `$f`. Always sign and verify the update metadata.

```powershell
python -B app/release/build.py --public --unsigned --terms $PrivateList --out $BuildOut --downloads $Downloads --webview2 $WebView --inno $Inno
$Product = Get-Content app/product.json -Raw | ConvertFrom-Json
$Version = $Product.version
.\tests\windows_update.ps1 -VersionFolder "$BuildOut\unpacked\app-$Version"
$Built = Join-Path $BuildOut "release\$($Product.name) $Version setup.exe"
$Installer = Join-Path $BuildOut "$($Product.name.Replace(' ', '-'))-$Version-setup.exe"
[IO.File]::Copy($Built, $Installer)
.\app\release\sign.ps1 -Setup $Installer -Key $UpdateKey -Out $UpdateOut
Copy-Item -LiteralPath $Installer -Destination $UpdateOut
python -B app/release/check_update.py $UpdateOut
```

Use the hyphenated copy in the update folder for upload. Its filename must
match the signed download address and the name checked by the installer.
Test upgrading from the previous version and preserving the existing run selection, prompts, history, model choice and disk. Confirm that the Windows launcher still accepts the signed update.

## Final checks and release

Compare the `source` line of the extracted Windows `BUILD.txt` with the Mac
`Contents/Resources/Payload/source/mac-runtime.json` commit and the release
commit from `git rev-parse HEAD`. All three must match. The separate Windows
`commit` line identifies packaged contents and is not the source revision.
Check that the Mac app menu can switch automatic checks off and on, that this
choice survives a relaunch and that a manual check still works while off.
On Windows, check the corresponding switch under Settings, Application.
Both clients should offer an update before installing it.

On both systems validate a fresh installation, the original Run Management tabs, a checkpoint and a switch. With the operator's approval use disposable runs to verify Start, one message, normal stop, VM boot and Screen, the network switch in both positions and confirmed shutdown. Exercise emergency stop only on a dedicated test system with explicit consent. Verify that idle updates preserve data and a busy service keeps its run.

After approval, publish one GitHub release tagged `v<version>`. Include the final Windows installer, `update.json`, `update.json.sig`, the release arm64 DMG, its checksum and a link to the Mac guide at that exact tag. Include `appcast.xml` only for a notarized Sparkle release. Keep filenames as generated. Make the release latest only when both update channels are complete. Recheck the live Windows assets with `python -B app/release/check_update.py --page` and check the Mac menu against the live release. Editing GitHub source alone changes no installed app.
