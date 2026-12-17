---
name: zed-repatch
description: Re-apply the soft-wrap patch to a fresh copy of Zed after Zed is updated (by brew or its own updater), so "soft_wrap": "none" stops wrapping at 512 columns. Use when the user says Zed was updated/upgraded and asks to re-copy, re-patch or re-apply the patch, or when the patched "Zed Nowrap.app" is older than /Applications/Zed.app.
---

# Re-patch Zed Nowrap after a Zed update

## Locations

- Original app (brew cask `zed`): `/Applications/Zed.app` - **never modify it**
- Patched copy: `$HOME/workspaces/claude/tmp/zed-nowrap/Zed Nowrap.app` (override the folder with `ZED_NOWRAP_DIR`)
- Patcher repo (public, MIT): `$HOME/workspaces/claude/tmp/zed-softwrap-patch` (its `origin` remote is the GitHub repo).
  This skill is part of that repo, under `.claude/skills/zed-repatch/`, so it is public too.
- Helper: `.claude/skills/zed-repatch/scripts/stage_and_patch.sh` (finds the repo from its own location)

## Rules

- Patch only copies. Never write into `/Applications/Zed.app`.
- Never quit or kill a running Zed. Swap only when `pgrep -fl "MacOS/zed"` shows nothing; otherwise stage the new copy and ask the user to quit Zed.
- Commit with the git identity already configured locally in the repo (do not change it). Ask before every push - the repo is public.
- The repo must never contain Zed code, binaries or private info (names, emails, home paths).
  That includes this skill: keep its paths `$HOME`-relative and its text free of usernames.

## Steps

1. **Check state.** Compare versions and look for running instances:
   ```sh
   defaults read /Applications/Zed.app/Contents/Info.plist CFBundleShortVersionString
   defaults read "$HOME/workspaces/claude/tmp/zed-nowrap/Zed Nowrap.app/Contents/Info.plist" CFBundleShortVersionString
   pgrep -fl "MacOS/zed" || echo "no Zed running"
   git -C "$HOME/workspaces/claude/tmp/zed-softwrap-patch" status -sb
   ```
   If the versions match, the copy is already current - tell the user and stop.

2. **Stage, patch and verify:**
   ```sh
   bash "$HOME/workspaces/claude/tmp/zed-softwrap-patch/.claude/skills/zed-repatch/scripts/stage_and_patch.sh"
   ```
   It copies the app to `Zed Nowrap new.app`, dry-runs, patches, re-signs, and disassembles every
   patched address. Set `ZED_COLUMNS=32768` (or 2048/8192/524288) for a different limit; the default is 131072.
   - `STAGED OK` -> continue to step 3.
   - Exit 2 `PATCHER REFUSED` -> the new Zed compiled the code differently. Go to "When the patcher refuses".
   - `VERIFICATION FAILED` / other error -> stop and report the output. Do not swap.

3. **Swap** only if no Zed is running (check again right before):
   ```sh
   cd "$HOME/workspaces/claude/tmp/zed-nowrap"
   pgrep -fl "MacOS/zed" || { rm -rf "Zed Nowrap.app" && mv "Zed Nowrap new.app" "Zed Nowrap.app"; }
   codesign --verify --deep --strict "Zed Nowrap.app" && defaults read "$PWD/Zed Nowrap.app/Contents/Info.plist" CFBundleShortVersionString
   ```
   If Zed is running, leave the staged copy and give the user these commands to run after quitting.

4. **Repo.** Add the new version to both "tested on" lines in `README.md` (intro paragraph and the
   Caveats `**Tested**` bullet), commit locally, then ask the user before pushing.

5. **Report**: versions old -> new, whether the script needed changes, that every site verified,
   whether the swap happened, and the repo commit / push status.

## When the patcher refuses

The patcher writes nothing unless it finds exactly 2 wrap sites and 2 row-layout functions it fully
understands. A refusal means new codegen, not breakage. Work it out like the 1.31.0 change:

1. Check the source still has the same logic for the new tag (`vX.Y.Z`):
   ```sh
   gh api "repos/zed-industries/zed/contents/crates/editor/src/editor.rs?ref=vX.Y.Z" -H "Accept: application/vnd.github.raw" | grep -n "const MAX_LINE_LEN"
   gh api "repos/zed-industries/zed/contents/crates/editor/src/element.rs?ref=vX.Y.Z" -H "Accept: application/vnd.github.raw" | grep -n "SoftWrap::None => \|max_line_len"
   ```
   If the constant or logic changed (or was removed), tell the user before changing anything - the patch may be unnecessary or need a new design.
2. Find the 1024 sites in the staged binary: 0x400/0x401 immediates (`cmp`, `mov`, `add`) near the
   UTF-8 boundary loop `cmn wN, #0x41`, grouped by function using `LC_FUNCTION_STARTS`
   (the patcher's `load_cmds` / `function_starts` helpers can be imported). Disassemble around them with
   `/opt/homebrew/opt/llvm/bin/llvm-objdump -d --no-show-raw-insn --start-address=... --stop-address=...`.
3. Generalize `patch_zed_nowrap.py` to accept the new shape while still refusing anything it does not understand.
4. **Regression:** the new script must still patch older layouts identically. Rebuild an unpatched
   older binary (the current `Zed Nowrap.app` with its patched immediates reverted to 0x400/0x401/512.0,
   in the scratchpad), patch it, and compare `__text` byte-for-byte with the current patched copy.
5. Update README "How it works" and the script docstring, scan for private info and em dashes,
   commit, ask before pushing. Then continue at step 2 above.
