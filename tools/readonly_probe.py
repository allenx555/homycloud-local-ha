"""Source-tree entry point for the same read-only check shipped in the Release ZIP."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from custom_components.homycloud_local.check_home import main


if __name__ == '__main__':
    raise SystemExit(main())
