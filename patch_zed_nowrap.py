#!/usr/bin/env python3
"""
Patch a COPY of Zed (macOS arm64) so `"soft_wrap": "none"` stops wrapping at 512 columns.

Background: Zed's editor uses a single maximum-line-length constant of 1024. With
soft wrap set to "none" it still wraps at half of that (512 columns), and the code
that lays out each display row cuts the row off at the full 1024 bytes. Both values
are compile-time constants inlined into machine code, so this script finds the
instructions by pattern and rewrites their immediates:
  * 2 sites: `movi vN.2s, #0x44, lsl #24` (512.0f) + fmul + frintp -> COLUMNS as f32
  * 2 compiled copies of the row-layout routine, 6-7 sites each,
    0x400/0x401 cmp, mov and add immediates -> 2 * COLUMNS bytes
It refuses to write anything unless it finds exactly the expected sites.

Usage:
  patch_zed_nowrap.py "/path/to/Zed copy.app" [--columns 131072]
The copy is re-signed ad hoc afterwards (skip with --no-sign).
"""
import argparse, bisect, os, struct, subprocess, sys

# movi .2s, #imm8, lsl #24 can only express these float powers of 4.
COLUMN_CHOICES = {2048: 0x45, 8192: 0x46, 32768: 0x47, 131072: 0x48, 524288: 0x49}


def die(msg):
    sys.exit(f"error: {msg}")


def load_cmds(buf):
    magic, cputype, _, _, ncmds, _, _, _ = struct.unpack_from("<IiiIIIII", buf, 0)
    if magic != 0xFEEDFACF or cputype != 0x0100000C:
        die("binary is not a thin arm64 Mach-O")
    off = 32
    text = fstarts = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", buf, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            segname = buf[off + 8:off + 24].rstrip(b"\0")
            vmaddr, _, fileoff = struct.unpack_from("<QQQ", buf, off + 24)
            nsects = struct.unpack_from("<I", buf, off + 64)[0]
            for s in range(nsects):
                so = off + 72 + s * 80
                sect = buf[so:so + 16].rstrip(b"\0")
                if segname == b"__TEXT" and sect == b"__text":
                    addr, sz, foff = struct.unpack_from("<QQI", buf, so + 32)
                    text = (addr, sz, foff)
            if segname == b"__TEXT":
                base = vmaddr - fileoff
        elif cmd == 0x26:  # LC_FUNCTION_STARTS
            fstarts = struct.unpack_from("<II", buf, off + 8)
        off += size
    if not text or not fstarts:
        die("could not find __text or LC_FUNCTION_STARTS")
    return base, text, fstarts


def function_starts(buf, base, dataoff, datasize):
    p, end, addr, out = dataoff, dataoff + datasize, base, []
    while p < end:
        v = s = 0
        while True:
            b = buf[p]; p += 1
            v |= (b & 0x7F) << s; s += 7
            if b < 0x80:
                break
        if v == 0:
            break
        addr += v
        out.append(addr)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app", help="path to the COPY of Zed.app to patch in place")
    ap.add_argument("--columns", type=int, default=131072, choices=sorted(COLUMN_CHOICES))
    ap.add_argument("--no-sign", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    app = os.path.abspath(a.app)
    if app.rstrip("/") == "/Applications/Zed.app":
        die("refusing to patch the original /Applications/Zed.app - patch a copy")
    binpath = os.path.join(app, "Contents/MacOS/zed")
    buf = bytearray(open(binpath, "rb").read())
    base, (taddr, tsize, toff), (fsoff, fssize) = load_cmds(buf)
    starts = function_starts(buf, base, fsoff, fssize)

    n = tsize // 4
    ins = list(struct.unpack_from("<%dI" % n, buf, toff))
    addr_of = lambda i: taddr + i * 4

    is_cmp = lambda x, imm: (x & 0x7FFFFC1F) == (0x7100001F | (imm << 10))  # cmp w/x, #imm (sh=0)
    is_mov400 = lambda x: (x & 0x7FFFFFE0) == 0x52808000                     # movz w/x, #0x400
    is_bcond = lambda x, c: (x & 0xFF00001F) == (0x54000000 | c)
    is_cset_hi = lambda x: (x & 0x7FFFFFE0) == 0x1A9F97E0                    # cset ?, hi
    HI, LS, LO, NE, EQ = 8, 9, 3, 1, 0

    # ---- 1. wrap width: movi v.2s, #0x44, lsl #24 ; fmul s, s, v ; frintp ----
    wrap_sites = []
    for i in range(n - 2):
        x = ins[i]
        if (x & 0xBFFFFFE0) == 0x0F026480:
            rd = x & 31
            m, f = ins[i + 1], ins[i + 2]
            if ((m & 0xFFE0FC00) == 0x1E200800 and ((m >> 16) & 31 == rd or (m >> 5) & 31 == rd)
                    and (f & 0xFFFFFC00) == 0x1E24C000):
                wrap_sites.append(i)

    # ---- 2. row-layout truncation: find the functions, then every 1024 immediate in them ----
    # Anchor: `cmp x, #0x400; cset w, hi; [up to 2 other insns]; cmp x, #0x401; b.lo`
    # (the "line exceeded max len" test), with the UTF-8 char-boundary loop
    # (`cmn w, #0x41`) shortly after.
    def kind(j):
        x = ins[j]
        if is_cmp(x, 0x400):
            return "cmp"
        if is_cmp(x, 0x401):
            return "cmp401"
        if is_mov400(x):
            return "mov"
        if (x & 0x7FFFFC00) == 0x11100000:  # add w/x, w/x, #0x400 (sh=0)
            return "add"
        if (x & 0x7FFFFC00) in (0x51100000, 0x31100000, 0x71100000):
            return "unknown"  # sub/adds/subs #0x400 etc.: present but not understood
        return None

    funcs = {}
    for i in range(n - 48):
        if not (is_cmp(ins[i], 0x400) and is_cset_hi(ins[i + 1])):
            continue
        j = next((j for j in range(i + 2, i + 5) if is_cmp(ins[j], 0x401) and is_bcond(ins[j + 1], LO)), None)
        if j is None or not any((y & 0xFFFFFC1F) == 0x3101041F for y in ins[j:j + 48]):
            continue
        k = bisect.bisect_right(starts, addr_of(i)) - 1
        funcs.setdefault((starts[k], starts[k + 1]), []).append(i)

    clusters = []
    for (f0, f1), anchors in funcs.items():
        i0, i1 = (f0 - taddr) // 4, (f1 - taddr) // 4
        sites = [(j, kind(j)) for j in range(i0, i1) if kind(j)]
        kinds = [s[1] for s in sites]
        bad = [hex(addr_of(j)) for j, kd in sites
               if kd == "unknown" or (kd == "cmp401" and not is_bcond(ins[j + 1], LO))]
        if len(anchors) != 1 or bad or kinds.count("mov") != 1 or kinds.count("cmp") + kinds.count("cmp401") < 4:
            die(f"row-layout function {hex(f0)} has an unexpected shape (anchors={len(anchors)}, "
                f"sites={kinds}, not understood={bad}) - nothing written")
        clusters.append(dict(func=(f0, f1), sites=sites))

    print(f"wrap-width sites: {[hex(addr_of(i)) for i in wrap_sites]}")
    for c in clusters:
        print(f"row-layout copy {hex(c['func'][0])}..{hex(c['func'][1])}: "
              + ", ".join(f"{kd}@{hex(addr_of(j))}" for j, kd in c["sites"]))
    if len(wrap_sites) != 2 or len(clusters) != 2:
        die(f"expected 2 wrap sites and 2 row-layout copies, found {len(wrap_sites)} and "
            f"{len(clusters)}; this Zed build differs - nothing written")

    cols = a.columns
    limit = cols * 2  # same 2:1 ratio upstream uses (512 cols / 1024 bytes)
    assert limit % 0x1000 == 0 and limit >> 12 <= 0xFFF
    print(f"patching: wrap at {cols} columns, render truncation at {limit} bytes")

    def set_imm12(i):
        # cmp/add ?, #L>>12, lsl #12
        x = ins[i]
        ins[i] = (x & ~((0xFFF << 10) | (1 << 22))) | (1 << 22) | ((limit >> 12) << 10)

    for i in wrap_sites:
        imm8 = COLUMN_CHOICES[cols]
        x = ins[i] & ~((7 << 16) | (31 << 5))
        ins[i] = x | (((imm8 >> 5) & 7) << 16) | ((imm8 & 31) << 5)
    for c in clusters:
        for j, kd in c["sites"]:
            if kd in ("cmp", "add"):
                set_imm12(j)
            elif kd == "cmp401":
                # `cmp #0x401; b.lo` means x <= 0x400. L+1 is not encodable, so use `cmp #L; b.ls`.
                set_imm12(j)
                ins[j + 1] = (ins[j + 1] & ~0xF) | LS
            elif kd == "mov":
                x = ins[j] & ~((3 << 21) | (0xFFFF << 5))
                if limit <= 0xFFFF:
                    ins[j] = x | (limit << 5)
                else:
                    assert limit % 0x10000 == 0
                    ins[j] = x | (1 << 21) | ((limit >> 16) << 5)

    if a.dry_run:
        print("dry run - nothing written")
        return
    struct.pack_into("<%dI" % n, buf, toff, *ins)
    tmp = binpath + ".patching"
    open(tmp, "wb").write(buf)
    os.chmod(tmp, 0o755)
    os.replace(tmp, binpath)
    print(f"wrote {binpath}")

    if not a.no_sign:
        ent = subprocess.run(["codesign", "-d", "--entitlements", "-", "--xml", app],
                             capture_output=True).stdout
        cmd = ["codesign", "--force", "--deep", "--sign", "-"]
        if ent.strip():
            entpath = os.path.join(app, "..", ".zed-entitlements.plist")
            open(entpath, "wb").write(ent)
            cmd += ["--entitlements", entpath]
        subprocess.run(cmd + [app], check=True)
        if ent.strip():
            os.remove(entpath)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        print("re-signed ad hoc and verified")


if __name__ == "__main__":
    main()
