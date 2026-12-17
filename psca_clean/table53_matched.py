"""Compatibility entry point for the archived 25-query MultiHop-RAG table."""
from pathlib import Path
import runpy
import sys

_archive = Path(__file__).resolve().parents[1] / "archive/section5_legacy/table53_matched.py"
_saved_path = sys.path[:]
try:
    if __name__ == "__main__":
        runpy.run_path(str(_archive), run_name="__main__")
    else:
        _exports = runpy.run_path(str(_archive))
        globals().update({k: v for k, v in _exports.items() if not k.startswith("_")})
finally:
    sys.path[:] = _saved_path
