#!/usr/bin/env python3
"""Fail if a credential-shaped string reaches the repository.

Cross-platform on purpose: developers are on Windows, CI is on Linux, and a
bash-only hook would silently not run for half the people who need it.

    python scripts/secret_scan.py [--all]

Default scans tracked files. `--all` includes untracked ones too.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Euri API key", re.compile(r"euri-[0-9a-f]{32,}")),
    ("LangSmith key", re.compile(r"lsv2_[a-z]{2}_[A-Za-z0-9]{16,}")),
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("Private key block", re.compile(r"BEGIN [A-Z ]*PRIVATE KEY")),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
]

SKIP_SUFFIXES = {".lock", ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf"}
SKIP_NAMES = {"package-lock.json", "secret_scan.py"}
SKIP_DIRS = {".git", "node_modules", ".venv", "dist", "__pycache__", ".ruff_cache", ".mypy_cache"}

# Placeholders are all-x / all-uppercase-X by convention in .env.example.
PLACEHOLDER = re.compile(r"^[xX]+$")

# Deliberate exceptions are marked inline, so every one is visible in review
# rather than buried in an allowlist nobody reads. Test fixtures that need a
# credential-*shaped* string (to prove redaction works) use this.
ALLOW_PRAGMA = "secret-scan: allow"


def tracked_files(include_untracked: bool) -> list[Path]:
    args = ["git", "ls-files"]
    if include_untracked:
        args += ["--others", "--exclude-standard", "--cached"]
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
    return [Path(line) for line in out.splitlines() if line]


def should_skip(path: Path) -> bool:
    if path.name in SKIP_NAMES or path.suffix.lower() in SKIP_SUFFIXES:
        return True
    return any(part in SKIP_DIRS for part in path.parts)


def main() -> int:
    include_untracked = "--all" in sys.argv
    findings: list[str] = []

    for path in tracked_files(include_untracked):
        if should_skip(path) or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        for lineno, line in enumerate(text.splitlines(), start=1):
            if ALLOW_PRAGMA in line:
                continue
            for label, pattern in PATTERNS:
                match = pattern.search(line)
                if not match:
                    continue
                # `euri-xxxxxx...` in .env.example is documentation, not a key.
                tail = match.group(0).split("-")[-1].split("_")[-1]
                if PLACEHOLDER.match(tail):
                    continue
                findings.append(f"{path}:{lineno}: {label}")

    if findings:
        print("Secret scan FAILED — credential-shaped strings found:", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        print(
            "\nIf this is a placeholder, use all-x (e.g. euri-xxxxxxxx). "
            "If it is real: remove it, rotate the credential, and move it to "
            "Secrets Manager.",
            file=sys.stderr,
        )
        return 1

    print("Secret scan clean.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
