import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "common"))
os.environ.setdefault("REPO_ROOT", str(ROOT))
os.environ.setdefault("CONTRACTS_DIR", str(ROOT / "contracts"))
os.environ.pop("CONSUL_HTTP_ADDR", None)          # las pruebas unitarias no registran servicios
