import sys
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
while _SCRIPTS_DIR in sys.path:
    sys.path.remove(_SCRIPTS_DIR)
sys.path.insert(0, _SCRIPTS_DIR)

from _prep.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
