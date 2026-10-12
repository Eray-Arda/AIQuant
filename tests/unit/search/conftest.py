"""The C0b tests' shared support module path (the C6 conftest pattern).

``pyproject.toml`` sets ``--import-mode=importlib``, under which a sibling helper module is not
importable by name, so this conftest makes its own directory importable (the only path it adds);
``c0b_support`` holds the synthetic PB1/PB5 builders the C0b test modules share.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
