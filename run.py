"""Start OCR Studio: `python run.py [--port N] [--host H] [--no-build]` (FR-1).

Builds frontend/dist when it is missing (npm install, then npm run build), then serves the API at /api and
the React app at / with uvicorn on config server.host:port.
"""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"

log = logging.getLogger("run")

Runner = Callable[[Sequence[str], Path], int]


def _run(cmd: Sequence[str], cwd: Path) -> int:
    return subprocess.run(list(cmd), cwd=cwd, check=False).returncode


def ensure_frontend(frontend: Path = FRONTEND, run: Runner = _run, npm: str | None = None) -> bool:
    """Build frontend/dist if index.html is missing. Returns True when a built app is available."""
    if (frontend / "dist" / "index.html").is_file():
        return True
    if not (frontend / "package.json").is_file():
        log.warning("No frontend at %s; serving the API only", frontend)
        return False
    npm = npm or shutil.which("npm")
    if not npm:
        log.warning("npm not found; serving the API only. Install Node.js to build the UI.")
        return False
    if not (frontend / "node_modules").is_dir() and run(
        [npm, "install", "--no-audit", "--no-fund"], frontend
    ):
        log.error("npm install failed; serving the API only")
        return False
    if run([npm, "run", "build"], frontend):
        log.error("npm run build failed; serving the API only")
        return False
    return (frontend / "dist" / "index.html").is_file()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Command-line options."""
    parser = argparse.ArgumentParser(description="Run OCR Studio")
    parser.add_argument("--port", type=int, default=None, help="port (default: config server.port)")
    parser.add_argument("--host", default=None, help="host (default: config server.host, 127.0.0.1)")
    parser.add_argument("--no-build", action="store_true", help="do not build the frontend if it is missing")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """Build the UI if needed and start uvicorn."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    sys.path.insert(0, str(BACKEND))
    from app.core.config import get_settings  # noqa: PLC0415 - after sys.path is set

    settings = get_settings()
    if not args.no_build:
        ensure_frontend()
    host = args.host or settings.server.host
    port = args.port or settings.server.port

    import uvicorn  # noqa: PLC0415

    log.info("OCR Studio on http://%s:%d (mock models: %s)", host, port, os.environ.get("MOCK_MODELS", "0"))
    uvicorn.run("app.main:create_app", factory=True, host=host, port=port, app_dir=str(BACKEND))


if __name__ == "__main__":
    main()
