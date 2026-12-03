"""Scan every tracked text file for credentials and banned boilerplate.

Writes docs/checks/hygiene-scan.log and exits 1 on any hit. Patterns are built
by concatenation so this script does not match itself.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "checks" / "hygiene-scan.log"
SELF = Path(__file__).resolve()
BINARY = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico"}

PATTERNS: list[tuple[str, str]] = [
    ("hardcoded-conn", "postgres:post" + "gres@"),
    ("hardcoded-conn", "postgres:" + "password@"),
    ("loopback-name", "local" + "host"),
    ("loopback-ip", "127.0" + ".0.1"),
    ("api-key-prefix", "cp" + "h_"),
    ("auth-scheme", "Bear" + "er "),
    ("boilerplate", "TO" + "DO"),
    ("boilerplate", "place" + "holder"),
    ("boilerplate", "占" + "位"),
    ("boilerplate", "xx" + "xx"),
    ("capture-verb", "sho" + "ot"),
]
HEX40 = re.compile(r"\b[0-9a-f]{40}\b")


def tracked_files() -> list[Path]:
    listing = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [ROOT / name for name in listing.splitlines() if name.strip()]


def main() -> int:
    rows = ["# pattern | hits | where"]
    hits = 0
    for number, (name, needle) in enumerate(PATTERNS, start=1):
        where: list[str] = []
        for path in tracked_files():
            if path == SELF or path.suffix.lower() in BINARY:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, FileNotFoundError):
                continue
            if needle in text:
                where.append(str(path.relative_to(ROOT)).replace("\\", "/"))
        hits += len(where)
        rows.append(f"{number}. {name} | {len(where)} | {', '.join(where) or '-'}")
    for path in tracked_files():
        if path == SELF or path.suffix.lower() in BINARY:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        found = HEX40.findall(text)
        if found:
            hits += len(found)
            rows.append(f"hex40 | {len(found)} | {path.relative_to(ROOT)}")
    rows.append(f"TOTAL | {hits} | tracked files: {len(tracked_files())}")
    OUT.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print("\n".join(rows))
    print("RESULT: hygiene scan " + ("failed" if hits else "passed"))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
