#!/usr/bin/env python3
"""Write a text file with lines longer than Zed's default soft-wrap-none limits (512 / 1024)."""
import sys

out = sys.argv[1] if len(sys.argv) > 1 else "long_lines_test.txt"
with open(out, "w") as f:
    f.write("short line\n")
    f.write("".join(f"{i:05d}-" for i in range(500)) + "END-3000\n")    # 3008 chars
    f.write("".join(f"{i:06d}=" for i in range(3000)) + "END-21000\n")  # 21009 chars
print(f"wrote {out}")
