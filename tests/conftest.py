"""Make project dependencies importable even if pytest runs from a stale venv."""
import glob
import importlib.util
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
REQUIRED = ("chess", "pymonad")


def _missing():
    return [m for m in REQUIRED if importlib.util.find_spec(m) is None]


if _missing():
    subprocess.run(["uv", "sync", "--quiet"], cwd=root, check=False)
    for sp in glob.glob(str(root / ".venv/lib/python3*/site-packages")):
        if sp not in sys.path:
            sys.path.append(sp)
