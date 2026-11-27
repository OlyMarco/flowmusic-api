"""Development entry point: ``python main.py``.

Equivalent to ``python -m flowmusic_api``. Kept so existing shortcut scripts and
container docs keep working after the move to a ``src/`` layout.
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from flowmusic_api.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main()
