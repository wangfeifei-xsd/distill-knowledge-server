import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routers import health, tasks, output, settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    s = get_settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    (s.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
    (s.data_dir / "output").mkdir(parents=True, exist_ok=True)

    from app.services.task_store import init_db
    await init_db(s.data_dir / "tasks.db")

    from app.services.task_queue import start_workers
    await start_workers()

    yield

    # Shutdown: 优雅停止 worker，避免 reload 时新旧进程重复消费
    from app.services.task_queue import stop_workers
    await stop_workers()


def create_app() -> FastAPI:
    app = FastAPI(
        title="distill-knowledge-server",
        description="多模态文件解析管线服务",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(tasks.router)
    app.include_router(output.router)
    app.include_router(settings.router)

    return app


app = create_app()
