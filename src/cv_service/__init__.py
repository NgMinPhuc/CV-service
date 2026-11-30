"""CV-service: CV/JD parsing, candidate skill profiles, evidence, and CV suggestions."""

from __future__ import annotations

import sys
from pathlib import Path

_GEN_DIR = Path(__file__).resolve().parent.parent / "gen"
if _GEN_DIR.is_dir() and str(_GEN_DIR) not in sys.path:
    sys.path.insert(0, str(_GEN_DIR))
