"""App factory: /api routers, Host/Origin protection and the built SPA with an index.html fallback."""

from __future__ import annotations

import importlib
import logging
import os
import pkgutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core import autolabel, registry
from app.core.config import REPO_ROOT, Settings, get_settings, mock_mode
from app.core.jobs import JobManager, set_manager

log = logging.getLogger(__name__)

DEFAULT_STATIC_DIR = REPO_ROOT / "frontend" / "dist"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


class OriginCheckMiddleware(BaseHTTPMiddleware):
    """Reject state-changing requests whose Origin is neither this server nor the Vite dev server (CSRF)."""

    def __init__(self, app, dev_origin: str | None) -> None:  # noqa: ANN001 - ASGI app
        super().__init__(app)
        self.dev_origin = dev_origin.rstrip("/") if dev_origin else None

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Return 403 for a foreign Origin on POST/PUT/PATCH/DELETE."""
        origin = request.headers.get("origin")
        if request.method not in SAFE_METHODS and origin is not None:
            own = f"{request.url.scheme}://{request.headers.get('host', '')}"
            allowed = {own, self.dev_origin} - {None}
            if origin.rstrip("/") not in allowed:
                return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)
        return await call_next(request)


def _include_api_routers(app: FastAPI) -> None:
    """Include `router` from every module in the app.api package, under the /api prefix."""
    try:
        package = importlib.import_module("app.api")
    except ModuleNotFoundError:
        return
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        module = importlib.import_module(f"app.api.{info.name}")
        router = getattr(module, "router", None)
        if isinstance(router, APIRouter):
            app.include_router(router, prefix="/api")


def _mount_spa(app: FastAPI, static_dir: Path) -> None:
    root = static_dir.resolve()
    index = root / "index.html"
    if not index.is_file():
        log.warning("Frontend build not found at %s; only /api is served", root)
        return

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        """Serve a built file, or index.html so client-side routes work on reload."""
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index)


def create_app(settings: Settings | None = None, static_dir: Path | None = None) -> FastAPI:
    """Build the FastAPI app. `static_dir` defaults to frontend/dist; tests pass a temp folder."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        registry.connect(settings)
        manager = JobManager(settings)
        autolabel.register(manager)  # before recovery, so recovered paused jobs can be resumed
        recovered = manager.recover()
        if any(recovered.values()):
            log.info("Startup recovery: %s", recovered)
        app.state.jobs = manager
        set_manager(manager)
        try:
            yield
        finally:
            manager.shutdown()
            set_manager(None)

    app = FastAPI(
        title="OCR Studio",
        version="0.1.0",
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings

    # Added last runs first: Host is checked before Origin.
    app.add_middleware(OriginCheckMiddleware, dev_origin=settings.server.dev_origin)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.server.allowed_hosts)

    @app.get("/api/health", tags=["system"])
    def health() -> dict[str, object]:
        """Liveness check; also reports whether mock mode is on."""
        return {"status": "ok", "mock": mock_mode()}

    _include_api_routers(app)
    env_static = os.environ.get("OCR_STUDIO_STATIC_DIR")  # tests and packaging can point elsewhere
    _mount_spa(app, static_dir or (Path(env_static) if env_static else DEFAULT_STATIC_DIR))
    return app
