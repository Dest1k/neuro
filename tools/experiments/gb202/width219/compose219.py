# SPDX-License-Identifier: MIT
"""Bind a width-only candidate to the B40 kit with its reviewed scope."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "profile212"))
from compose212 import main

if __name__ == "__main__":
    main(base_sha="ea4a99882618591d6c748e41b32f4157476f3bace83bfef29a397601ba494b9f")
