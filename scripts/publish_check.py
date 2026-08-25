"""Pre-publish safety net: scan every file git would publish for secrets
and personal data. Run before ANY push:

    python scripts/publish_check.py

Personal markers (your username, project codenames...) live in the
UNTRACKED file config/publish_blocklist.txt - one per line. That file never
gets published, so the scanner itself carries no personal data.

Exit code 0 = clean to push, 1 = red flags found.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SECRET_PATTERNS = {
    "Gemini legacy key": re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    "Gemini AQ-style key": re.compile(r"AQ\.Ab8[A-Za-z0-9_\-]{5,}"),
    "IG sessionid cookie": re.compile(r"sessionid[^=\n]*=[^;\s]{10,}", re.I),
    "Generic long token": re.compile(
        r"(?<![A-Za-z0-9])[A-Za-z0-9_\-]{60,}(?![A-Za-z0-9])"),
}
ALLOWED_IN = {".env.example": {"PASTE_KEY"}}


def load_personal_markers() -> list[str]:
    f = ROOT / "config" / "publish_blocklist.txt"
    if not f.exists():
        return []
    return [m.strip() for m in f.read_text(encoding="utf-8").splitlines()
            if m.strip() and not m.startswith("#")]


def git_would_add() -> list[Path]:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--cached", "--others",
         "--exclude-standard"],
        capture_output=True, text=True).stdout
    return [ROOT / line for line in out.splitlines() if line.strip()]


def main() -> int:
    files = git_would_add()
    markers = load_personal_markers()
    print(f"git would publish {len(files)} file(s) "
          f"(personal markers loaded: {len(markers)})\n")

    problems = []
    for f in files:
        rel = f.relative_to(ROOT).as_posix()
        try:
            if f.stat().st_size > 2_000_000:
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        allow = ALLOWED_IN.get(rel, set())
        for name, pat in SECRET_PATTERNS.items():
            for m in pat.finditer(text):
                snippet = m.group(0)[:24]
                problems.append(f"  SECRET [{name}] in {rel}: {snippet}...")
        for marker in markers:
            if any(marker in a for a in allow):
                continue
            if marker.lower() in text.lower():
                problems.append(f"  PERSONAL marker '{marker}' in {rel}")

    must_not_exact = {".env"}
    must_not_prefixes = ("config/cookies", "imports/", "media/", "derived/",
                         "logs/", "runtime/", ".cache/", ".tmp/")
    for f in files:
        rel = f.relative_to(ROOT).as_posix()
        if rel in must_not_exact or rel.startswith(must_not_prefixes) \
                or rel == "data/catalog.db":
            problems.append(f"  IGNORED-FILE LEAKED into staging: {rel}")
        if rel.endswith("cookies.txt"):
            problems.append(f"  COOKIE FILE staged: {rel}")

    if problems:
        print("RED FLAGS - do NOT push:\n")
        print("\n".join(problems[:80]))
        if len(problems) > 80:
            print(f"  ... and {len(problems) - 80} more")
        return 1
    print("CLEAN - no secrets/personal markers in the publish set.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
