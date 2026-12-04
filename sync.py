#!/usr/bin/env python3
"""Convenient top-level CLI runner for Tally -> Supabase -> Google Sheets Sync.

Usage:
    python sync.py --verify-only
    python sync.py --once
    python sync.py --once --force
    python sync.py --loop --interval 300
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from tally_sheets_sync.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
