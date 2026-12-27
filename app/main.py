"""FastAPI entrypoint for fake-toko — standalone Toko (東光電気工事) emulator."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI

from app.clock import VirtualClock
from app.config import TokoConfig
from app.control import build_control_router
from app.db import TokoDb
from app.faults import FaultInjector
from app.oidc import MockEntraOidc, build_oidc_router
from app.pull_worker import PullWorker
from app.routes_api import build_api_router
from app.s3_client import build_s3_gateway
from app.seed import seed_erp
from app.ui import build_ui_router

log = logging.getLogger("fake_toko")


@dataclass
class AppContext:
    cfg: TokoConfig
    clock: VirtualClock
    db: TokoDb
    s3: object
    faults: FaultInjector
    worker: PullWorker
    oidc: MockEntraOidc
    relay_format: str


def create_app(cfg: TokoConfig | None = None) -> FastAPI:
    conf = cfg or TokoConfig.from_env()
    clock = VirtualClock()
    db = TokoDb(conf.sqlite_path)
    seed_erp(db, profile=conf.seed_profile)
    s3 = build_s3_gateway(conf)
    faults = FaultInjector()
    worker = PullWorker(conf, db, s3, faults, clock)
    oidc = MockEntraOidc(conf)
    ctx = AppContext(
        cfg=conf,
        clock=clock,
        db=db,
        s3=s3,
        faults=faults,
        worker=worker,
        oidc=oidc,
        relay_format=conf.relay_format,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task: asyncio.Task | None = None
        if conf.pull_interval_sec > 0:
            async def _loop():
                while True:
                    try:
                        await asyncio.to_thread(worker.pull_once)
                    except Exception as exc:
                        log.warning("background pull failed: %s", exc)
                    await asyncio.sleep(conf.pull_interval_sec)

            task = asyncio.create_task(_loop())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()

    application = FastAPI(title="fake-toko (Toko Emulator)", version="1.0.0", lifespan=lifespan)
    application.state.ctx = ctx

    @application.get("/healthz")
    async def healthz():
        return {"ok": True, "service": "fake-toko", "clockJst": clock.now_iso_jst(), "s3Mode": conf.s3_mode}

    application.include_router(build_ui_router())
    application.include_router(build_api_router(ctx))
    application.include_router(build_oidc_router(oidc))
    application.include_router(build_control_router(ctx))
    return application


app = create_app()
