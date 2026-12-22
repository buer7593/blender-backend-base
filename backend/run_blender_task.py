from pathlib import Path
import sys


backend_root = Path(__file__).resolve().parent
if str(backend_root) not in sys.path:
    sys.path.insert(0, str(backend_root))

from blender_backend.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
