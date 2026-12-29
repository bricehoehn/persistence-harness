# Making a release of the fork's Windows installer

## Before (an AI helper)

1. Raise `version` in `app/release/fork-product.json`. It counts by itself, always upwards, and is never below the
   original's number in `app/product.json`. The notes say which version of the original is in it.
2. Open a pull request. "Windows installer" and "Tests" have to pass.
   When it changes how signing works, the jobs `mac` and `signature` have to pass too, and GitHub may be slow to find
   a Mac. Otherwise both read "skipped", and a release never waits for them.

## The release (the owner)

1. Merge the pull request.
2. On GitHub: **Actions**, **Windows installer**, **Run workflow**. Branch `main`, a few words on what is new, **Run
   workflow**. It builds and tries the installer, then makes a draft release that only the owner sees.
3. On the Mac: open **Releases**, the draft, and download `update.json`.
4. Double-click **Sign harness update** on the desktop. Pick the secret key, then `update.json`. It says SIGNED and
   shows `update.json.sig`.
5. On the draft: the pencil, drop `update.json.sig` into the box for files, **Publish release**.
6. **Actions**, **Check a published release** turns green. Installed copies then offer the version by themselves.

A draft that is not published reaches nobody. A second "Run workflow" for the same number replaces the draft, and
then `update.json` has to be signed again, because it names that very file.

`update.json` counts for 365 days. If no new version came by then, raise the number and make a release again.

## The signing file

`app/release/sign-on-mac.command`, saved once on the owner's desktop. It needs nothing that macOS does not have. It
takes a key saved by an SSH app (OpenSSH), PKCS#8 or PEM, compares it with the public half first, and only reads the key file.
Do not fetch it anew from GitHub for each release: whoever could change it there would get at the key.
