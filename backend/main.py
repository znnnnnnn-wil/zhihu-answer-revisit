"""应用组装及资源生命周期。"""

from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI

from .analysis import router as analysis_router
from .checks import router as checks_router
from .corrections import create_router as corrections_router, initialize_database


def create_app(database_path: Path) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        initialize_database(database_path)
        yield

    app = FastAPI(title="知乎教程勘误", lifespan=lifespan)
    app.include_router(analysis_router)
    app.include_router(checks_router)
    app.include_router(corrections_router(database_path))
    return app


default_database = Path(__file__).with_name("corrections.sqlite3")
app = create_app(Path(os.environ.get("ZHIHU_CORRECTIONS_DB", default_database)))
