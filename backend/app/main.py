"""FastAPI app: API routers, built frontend (SPA) and lifespan wiring."""

from __future__ import annotations

import logging
import mimetypes
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    batches,
    calibration,
    cam,
    cam_5ax,
    cam_sop,
    drawings,
    dual_input,
    families,
    feedback,
    health,
    integrations,
    jobs,
    kiosk,
    nc,
    printing,
    qc,
    quotes,
    revisions,
    shopfloor,
    softjaws,
    templates,
    tools,
    turn_mill,
)
from app.auth_bridge import BridgeAuthMiddleware, router as auth_bridge_router
from app.config import PROJECT_ROOT, Settings, get_settings
from app.db import JobStore
from app.services.deepseek_client import LLMClient, make_client
from app.services.pipeline import Pipeline
from app.version import get_version

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
mimetypes.add_type("application/manifest+json", ".webmanifest")  # not in the Windows registry by default
mimetypes.add_type("image/svg+xml", ".svg")
log = logging.getLogger("chamfer")


def create_app(settings: Settings | None = None, llm: LLMClient | None = None, use_process_pool: bool = True) -> FastAPI:
    settings = settings or get_settings()
    settings.jobs_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        store = JobStore(settings.db_path)
        await store.init()
        n = await store.recover_interrupted()
        if n:
            log.warning("marked %d interrupted job(s) as failed", n)
        factory = None
        if use_process_pool:
            def factory(workers: int | None = None):
                return ProcessPoolExecutor(max_workers=workers or max(1, settings.cad_workers),
                                           mp_context=multiprocessing.get_context("spawn"))
        client = llm or make_client(settings)
        app.state.settings = settings
        app.state.store = store
        app.state.pipeline = Pipeline(settings, store, client, factory)
        app.state.pipeline.warmup()  # import OCCT in the workers now so PATCH /spec rebuilds stay ~1 s
        from app.services.template_engine import ensure_builtins

        ensure_builtins(settings)
        # v3.0: webhook outbox dispatcher + watch-folder daemon (local asyncio tasks, no broker)
        from app.services.watchfolder import WatchfolderService
        from app.services.webhooks import WebhookDispatcher

        app.state.watchfolder = WatchfolderService(settings, store, app.state.pipeline)
        app.state.webhook_dispatcher = WebhookDispatcher(settings, store)
        if settings.watchfolder_enabled:
            app.state.watchfolder.start()
        if settings.webhook_worker_enabled:
            app.state.webhook_dispatcher.start()
        log.info("DeepSeek: %s | data dir: %s", "enabled" if settings.llm_enabled else "MOCK (no API key)",
                 settings.data_dir)
        if settings.trusted_hosts_set:
            log.info("Trusted internal proxy hosts (CHAMFER_TRUSTED_HOSTS): %s",
                     ", ".join(sorted(settings.trusted_hosts_set)))
        try:
            yield
        finally:
            await app.state.watchfolder.stop()
            await app.state.webhook_dispatcher.stop()
            await app.state.pipeline.shutdown()

    app = FastAPI(title="Chamfer", version=get_version(), lifespan=lifespan)
    app.add_middleware(BridgeAuthMiddleware, settings=settings)
    app.include_router(auth_bridge_router)
    app.include_router(health.router)
    app.include_router(drawings.router)  # before templates (/templates/sketch-a4.pdf) and jobs (/jobs/from-*)
    app.include_router(dual_input.router)  # before jobs: /jobs/dual-input beats /jobs/{job_id}
    app.include_router(turn_mill.router)  # v4.5 before jobs: /jobs/turn-mill & /jobs/from-turn-mill-pdf
    app.include_router(templates.router)  # before jobs: /jobs/blank
    app.include_router(softjaws.router)  # before jobs: /artifacts/softjaws/<file> beats /artifacts/{path}
    app.include_router(jobs.router)
    app.include_router(tools.router)
    app.include_router(shopfloor.router)
    app.include_router(batches.router)
    app.include_router(revisions.router)
    app.include_router(quotes.router)
    app.include_router(feedback.router)
    app.include_router(nc.router)  # v3.0
    app.include_router(qc.router)
    app.include_router(integrations.router)
    app.include_router(kiosk.router)
    app.include_router(cam.router)  # v3.5 3-Tier Hybrid CAM Engine
    app.include_router(cam_5ax.router)  # v4.8 5-Axis Accessibility, Multi-Setup Handoff & Quoting v2
    app.include_router(families.router)  # v5.0 Parametric Product Families & Local FEM Pre-Check
    app.include_router(cam_sop.router)  # v5.5 Standardized 7-Step CAM SOP Engine
    app.include_router(calibration.router)  # v6.5 Closed-Loop QC & Cycle-Time Calibration
    app.include_router(printing.router)  # 3D Printing (FDM / Prusa) workflow & PrusaLink

    if FRONTEND_DIST.exists():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            candidate = (FRONTEND_DIST / full_path).resolve()
            if full_path and FRONTEND_DIST.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            # never cache the shell: a new build must be picked up on the next load (assets are content-hashed)
            return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    s = get_settings()
    uvicorn.run("app.main:app", host=s.host, port=s.port)
