# zed-softwrap-patch

A small script that patches a **copy** of the [Zed](https://zed.dev) editor on macOS (Apple Silicon)
so that `"soft_wrap": "none"` really means no wrapping.

Zed (tested on 1.30.2, 1.31.0 and 1.33.0) still wraps lines at **512 columns** when soft wrap is turned off, and
it cuts every display row off at **1024 bytes**. Both numbers are built into the app and there
is no setting for them. This script raises them to **131,072 columns** and **262,144 bytes** (by default).

> Not affiliated with or endorsed by Zed Industries. This repository contains no Zed code
> or binaries. The script edits a copy of the app that you already have installed, on your own
> machine. Use at your own risk.

## Requirements

- macOS on Apple Silicon (arm64), with Zed installed in `/Applications/Zed.app`
- Python 3 (no extra packages)
- `codesign`, included with macOS / Xcode Command Line Tools

## Usage

1. Quit Zed. Only one Zed instance can run at a time, so a running Zed would take over when you
   launch the patched copy.

2. Copy the app. The script refuses to patch `/Applications/Zed.app` itself.

   ```sh
   ditto /Applications/Zed.app "$HOME/Applications/Zed Nowrap.app"
   ```

3. Optional: preview what would be patched, without writing anything:

   ```sh
   python3 patch_zed_nowrap.py "$HOME/Applications/Zed Nowrap.app" --dry-run
   ```

4. Patch the copy. This also re-signs it with a local (ad-hoc) signature, keeping its entitlements:

   ```sh
   python3 patch_zed_nowrap.py "$HOME/Applications/Zed Nowrap.app"
   ```

5. Make sure your Zed settings contain:

   ```json
   "soft_wrap": "none"
   ```

6. Launch the copy and test it:

   ```sh
   python3 make_test_file.py /tmp/long_lines_test.txt
   open "$HOME/Applications/Zed Nowrap.app"
   ```

   Open `/tmp/long_lines_test.txt`. The 3,008-character and 21,009-character lines should each
   stay on one row and scroll horizontally.

### Options

| Option | Meaning |
|---|---|
| `--columns N` | Wrap limit in columns. One of `2048`, `8192`, `32768`, `131072` (default), `524288`. The row cut-off is set to `2 * N` bytes. |
| `--dry-run` | Find and print the patch sites, write nothing. |
| `--no-sign` | Do not re-sign the copy (it will not launch until you sign it yourself). |

The column values are limited to powers of 4 because the patched instruction can only hold
those floating-point values.

## How it works

The Zed binary has no debug symbols, so the script finds the code by instruction patterns instead
of fixed addresses:

1. **Wrap width (2 sites).** When soft wrap is off, the wrap width is computed as
   512.0 x the character width, rounded up. On arm64 that is a `movi vN.2s, #0x44, lsl #24`
   (512.0 as a float) followed by `fmul` and `frintp`. The script changes the immediate to the
   chosen column count.
2. **Row cut-off (2 compiled copies).** The code that lays out each display row compares the row
   length against 1024. The script finds each compiled copy of that routine by a fixed anchor
   (`cmp #0x400` / `cset hi` / `cmp #0x401` / `b.lo`, followed by the UTF-8 character-boundary loop),
   then rewrites every 1024 immediate inside that function: `cmp #0x400`, `cmp #0x401`,
   `mov #0x400` and `add #0x400` (6-7 sites per copy, depending on the Zed version).
   `cmp #0x401 / b.lo` (that is, `<= 1024`) becomes `cmp #limit / b.ls`, because `limit + 1`
   cannot be encoded.
3. Function boundaries come from the binary's `LC_FUNCTION_STARTS` table.

The script writes **only** if it finds exactly 2 wrap sites and 2 row-layout functions, each with
exactly one anchor, one `mov`, at least 4 compares and no 1024 immediate of a form it does not
understand. Otherwise it stops and leaves the file untouched.

Both limits need raising. If only the wrap width changed, rows longer than 1024 bytes would be
cut off instead of wrapped.

## After a Zed update

The patch is tied to the exact binary. When Zed updates:

1. Delete the old copy.
2. Copy the new `/Applications/Zed.app` again.
3. Rerun the script.

If the compiler output changed so that the patterns no longer match, the script reports it and
writes nothing.

## Caveats

- **Auto-update.** The copy's own auto-updater may replace it with an unpatched build. Disable
  `auto_update` in settings, or rerun the script after each update.
- **Keychain prompts.** The ad-hoc signature differs from Zed's official one, so macOS may ask
  again before the copy reads saved credentials.
- **Shared identity.** The copy and the original share settings and the single-instance lock.
  The `zed` command-line tool may still open the original app.
- **Performance.** Very long lines (up to the cut-off) are laid out in one piece, so huge
  minified files may render more slowly.
- **Tested** on Zed 1.30.2, 1.31.0 and 1.33.0, arm64.

## License

[MIT](LICENSE) - covers the scripts in this repository only, not Zed itself.
