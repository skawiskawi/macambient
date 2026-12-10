from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = str(Path(__file__).resolve().parent / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from macambient.app import AmbientController, main  # noqa: E402

__all__ = ["AmbientController", "main"]

if __name__ == "__main__":
    main()
