"""Make the project's .venv packages importable when pytest runs from another env."""
import glob
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
for sp in glob.glob(str(root / ".venv/lib/python3*/site-packages")):
    if sp not in sys.path:
        sys.path.append(sp)
