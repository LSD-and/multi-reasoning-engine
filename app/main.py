"""FastAPI 入口：生命周期、静态页、健康检查。"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import and_, or_, update

from app import __version__
from app.api.routes import router
from app.core.config import get_settings
from app.core.db import Database
from app.db.models import Run
from app.schemas.debate import HealthOut

WEB_DIR = Path(__file__).resolve().parent / "web"
logger = logging.getLogger("agon")


async def _mark_stale_runs(db: Database, stale_seconds: int) -> None:
    """只清理心跳超时的运行，避免多副本重启时误杀其他实例的任务。"""
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_seconds)
    async with db.session_factory() as session:
        await session.execute(
            update(Run)
            .where(
                Run.status.in_(("pending", "running")),
                or_(
                    and_(Run.heartbeat_at.is_(None), Run.created_at < cutoff),
                    Run.heartbeat_at < cutoff,
                ),
            )
            .values(
                status="failed",
                error="运行心跳超时（服务重启或任务中断）",
                finished_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()


async def _janitor(db: Database, stale_seconds: int) -> None:
    while True:
        await asyncio.sleep(60)
        try:
            await _mark_stale_runs(db, stale_seconds)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 清理任务不能拖垮服务
            logger.exception("清理残留运行失败")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()

    if settings.database_url.startswith("sqlite"):
        raw_path = settings.database_url.split("///", 1)[-1]
        if raw_path and raw_path != ":memory:":
            Path(raw_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    db = Database(settings.database_url, echo=settings.sql_echo)
    await db.create_all()
    await _mark_stale_runs(db, settings.stale_run_seconds)

    app.state.db = db
    app.state.settings = settings
    app.state.tasks = set()

    janitor = asyncio.create_task(
        _janitor(db, settings.stale_run_seconds), name="stale-run-janitor"
    )
    app.state.tasks.add(janitor)
    janitor.add_done_callback(app.state.tasks.discard)

    yield

    pending = [task for task in list(app.state.tasks) if not task.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    await db.dispose()


settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version=__version__,
    description="Multi 论证引擎：求解 → 质询 → 修订 → 深挖 → 收敛，输出攻击存活集与证据分级。",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)

app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@app.get("/healthz", response_model=HealthOut, tags=["system"])
async def healthz(request: Request) -> HealthOut:
    db: Database = request.app.state.db
    await db.ping()
    return HealthOut(
        status="ok",
        database="ok",
        version=__version__,
        time=datetime.now(timezone.utc),
    )
