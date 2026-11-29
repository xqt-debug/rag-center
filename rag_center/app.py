"""组装 HTTP、MCP 和应用进程的生命周期。"""

from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from fastapi import FastAPI

from .config import get_settings
from .controllers.http import register_http
from .controllers.mcp import MCPAuthMiddleware, build_mcp
from .repositories.db import Database
from .services.authentication import Auth
from .services.facade import Service


def create_app(settings=None):
    settings = settings or get_settings()
    settings.validate_deployment()
    db = Database(settings.database_url)
    auth, service = Auth(db, settings), Service(db, settings)
    mcp = build_mcp(service)
    mcp_app = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app):
        if settings.env != "production":
            await anyio.to_thread.run_sync(db.initialize)
        async with mcp.session_manager.run():
            yield
        db.engine.dispose()

    app = FastAPI(
        title="RAG Center",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs" if settings.env != "production" else None,
    )
    app.state.db, app.state.auth, app.state.service, app.state.mcp = db, auth, service, mcp

    frontend = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    register_http(app, settings, db.engine.dialect.name, auth, service, frontend)
    app.mount("/", MCPAuthMiddleware(mcp_app, auth))
    return app


app = create_app()
