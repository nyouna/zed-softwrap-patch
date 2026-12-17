#!/bin/bash
# Stage a fresh copy of /Applications/Zed.app as "Zed Nowrap new.app", patch it with
# the repo's patcher, and verify every patched instruction by disassembly.
# Never touches /Applications/Zed.app or the current "Zed Nowrap.app".
# Exit codes: 0 ok, 2 patcher refused (new Zed codegen), other = error.
set -u
NOWRAP_DIR="${ZED_NOWRAP_DIR:-$HOME/workspaces/claude/tmp/zed-nowrap}"
# This script lives in <repo>/.claude/skills/zed-repatch/scripts/
REPO="$(cd "$(dirname "$0")/../../../.." && pwd)"
PATCHER="$REPO/patch_zed_nowrap.py"
STAGE="$NOWRAP_DIR/Zed Nowrap new.app"
OBJDUMP="/opt/homebrew/opt/llvm/bin/llvm-objdump"
COLUMNS_ARG=(${ZED_COLUMNS:+--columns "$ZED_COLUMNS"})

[ -x "$OBJDUMP" ] || { echo "error: llvm-objdump not found at $OBJDUMP (brew install llvm)"; exit 1; }
[ -f "$PATCHER" ] || { echo "error: patcher not found at $PATCHER"; exit 1; }

echo "original: $(defaults read /Applications/Zed.app/Contents/Info.plist CFBundleShortVersionString)"
echo "current copy: $(defaults read "$NOWRAP_DIR/Zed Nowrap.app/Contents/Info.plist" CFBundleShortVersionString 2>/dev/null || echo none)"

rm -rf "$STAGE"
ditto /Applications/Zed.app "$STAGE" || exit 1

DRY=$(python3 -I "$PATCHER" "$STAGE" --dry-run "${COLUMNS_ARG[@]}" 2>&1)
rc=$?
echo "$DRY"
if [ $rc -ne 0 ]; then
    echo "PATCHER REFUSED (exit $rc): this Zed build's code differs. Staged copy left unpatched at: $STAGE"
    exit 2
fi

python3 -I "$PATCHER" "$STAGE" "${COLUMNS_ARG[@]}" | tail -3 || exit 1

# Verify: every address printed by the dry run must now hold the new immediate.
BIN="$STAGE/Contents/MacOS/zed"
fail=0
SITES=$( { echo "$DRY" | grep '^wrap-width sites:' | grep -oE '0x[0-9a-f]+'; \
           echo "$DRY" | grep -oE '@0x[0-9a-f]+' | tr -d '@'; } )
n=$(echo "$SITES" | grep -c .)
echo "verifying $n patched sites"
[ "$n" -ge 14 ] || { echo "error: expected at least 14 sites, got $n"; exit 1; }
for a in $SITES; do
    line=$("$OBJDUMP" -d --no-show-raw-insn --start-address=$a --stop-address=$((a + 8)) "$BIN" \
           | tail -n 2 | sed 's/<_[^>]*>//g' | tr -s ' \t\n' ' ')
    if echo "$line" | grep -qE 'movi\.2s v[0-9]+, #0x4[5-9], lsl #24|#0x[0-9a-f]+, lsl #12|mov w[0-9]+, #0x[0-9a-f]{4,}'; then
        echo "ok   $line"
    else
        echo "BAD  $line"; fail=1
    fi
done
codesign --verify --deep --strict "$STAGE" && echo "staged copy signature OK" || fail=1
codesign --verify --deep --strict /Applications/Zed.app && echo "original signature OK" || fail=1
[ $fail -eq 0 ] && echo "STAGED OK: $STAGE" || { echo "VERIFICATION FAILED"; exit 1; }
