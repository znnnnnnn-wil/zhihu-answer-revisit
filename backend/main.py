"""应用组装及资源生命周期。"""

from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from .api import router as analysis_router
from .checks import CheckManager, router as checks_router
from .corrections import create_router as corrections_router, initialize_database
from .confirmations import create_router as confirmations_router, initialize_confirmations


def create_app(database_path: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        initialize_database(database_path)
        initialize_confirmations(database_path)
        manager = CheckManager(database_path=database_path)
        app.state.check_manager = manager
        try:
            yield
        finally:
            await run_in_threadpool(manager.close)

    app = FastAPI(title="知乎教程勘误", lifespan=lifespan)
    app.include_router(analysis_router)
    app.include_router(checks_router)
    app.include_router(corrections_router(database_path))
    app.include_router(confirmations_router(database_path))
    return app


default_database = Path(__file__).with_name("corrections.sqlite3")
app = create_app(Path(os.environ.get("ZHIHU_CORRECTIONS_DB", default_database)))
