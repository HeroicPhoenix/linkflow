"""Launch local development; supply DB_* for a dedicated development schema."""

import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
defaults = {
    "PUBLIC_BASE_URL": "http://127.0.0.1:5173",
    "ALLOWED_HOSTS": "localhost,127.0.0.1",
    "DEVELOPMENT": "true",
    "DATA_DIR": str(ROOT / ".artifacts" / "dev-data"),
}
for key, value in defaults.items():
    os.environ.setdefault(key, value)
sys.path.insert(0, str(ROOT))
uvicorn.run(
    "backend.app:create_app", factory=True, host="127.0.0.1", port=8000, access_log=False, proxy_headers=False
)
