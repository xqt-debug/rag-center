"""注册 HTTP 路由、请求校验和响应处理。"""

import hmac
from pathlib import Path

import anyio
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from ..config import Settings
from ..errors import DomainError, require
from ..services.authentication import Auth
from ..services.facade import Service


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
    password: str = Field(min_length=1, max_length=256)


class RegisterInput(LoginInput):
    password: str = Field(min_length=8, max_length=256)


class AuthValidationErrorDetail(BaseModel):
    code: str
    message: str


class AuthValidationErrorResponse(BaseModel):
    error: AuthValidationErrorDetail


def register_http(
    app: FastAPI, settings: Settings, database_dialect: str, auth: Auth, service: Service, frontend: Path
) -> None:
    @app.exception_handler(DomainError)
    async def domain_error(request, exc):
        return JSONResponse({"error": exc.payload()}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.scope.get("endpoint") in (login, register):
            # 校验明细可能包含原始字段值或请求体。认证接口只返回固定文案。
            response = AuthValidationErrorResponse(
                error=AuthValidationErrorDetail(code="invalid_input", message="请检查账号和密码格式")
            )
            return JSONResponse(response.model_dump(), status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, exc):
        return JSONResponse(
            {"error": {"code": "database_unavailable", "message": "数据服务暂时不可用，请稍后重试"}}, 503
        )

    @app.middleware("http")
    async def security_headers(request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            allowed_origins = {settings.public_url.rstrip("/")}
            if settings.env == "development":
                # 浏览器将 localhost 和 127.0.0.1 视为不同来源。
                # 开发环境明确放行网页服务及前端开发服务器的两种本地地址。
                # 不使用请求中的 Host 直接扩展信任范围，生产环境仍仅信任配置地址。
                allowed_origins |= {
                    "http://localhost:8000",
                    "http://127.0.0.1:8000",
                    "http://localhost:5173",
                    "http://127.0.0.1:5173",
                }
            if origin and origin not in allowed_origins:
                return JSONResponse(
                    {"error": {"code": "origin_rejected", "message": "请求来源不受信任"}}, 403
                )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith(("/api/", "/mcp")):
            response.headers["Cache-Control"] = "no-store"
        return response

    def web_principal(request):
        p = auth.authenticate(session_token=request.cookies.get("rag_session"))
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            require(
                hmac.compare_digest(request.headers.get("x-csrf-token", ""), p.csrf or ""),
                "csrf_failed",
                "登录状态校验失败，请刷新页面",
                403,
            )
        return p

    @app.get("/api/health")
    def health():
        return {
            "status": "ok",
            "environment": settings.env,
            "embedding_provider": settings.embedding_provider,
            "embedding_configured": settings.embedding_provider == "openai-compatible"
            and bool(settings.embedding_api_key.strip()),
            "database": database_dialect,
            "max_file_mb": settings.max_file_mb,
            "login_mode": "password",
        }

    def login_response(token: str, user: dict):
        response = JSONResponse(user)
        response.set_cookie(
            "rag_session",
            token,
            httponly=True,
            secure=settings.env == "production",
            samesite="strict",
            max_age=settings.session_ttl,
            path="/",
        )
        return response

    auth_validation_response = {
        422: {"model": AuthValidationErrorResponse, "description": "账号或密码格式无效"}
    }

    @app.post("/api/auth/login", responses=auth_validation_response)
    def login(body: LoginInput, request: Request):
        return login_response(
            *auth.login(body.username, body.password, request.client.host if request.client else "unknown")
        )

    @app.post("/api/auth/register", status_code=201, responses=auth_validation_response)
    def register(body: RegisterInput, request: Request):
        response = login_response(
            *auth.register(body.username, body.password, request.client.host if request.client else "unknown")
        )
        response.status_code = 201
        return response

    @app.get("/api/auth/me")
    def me(request: Request):
        return auth.current_user(web_principal(request))

    @app.post("/api/auth/logout")
    def logout(request: Request):
        web_principal(request)
        auth.logout(request.cookies.get("rag_session"))
        response = JSONResponse({"logged_out": True})
        response.delete_cookie("rag_session")
        return response

    @app.post("/api/actions/{action}")
    def action(action: str, body: dict, request: Request):
        p = web_principal(request)
        # 完整密钥不得写入幂等回执缓存。
        request_id = None if action == "create_api_key" else request.headers.get("idempotency-key")
        return service.run(p, action, body, request_id)

    @app.put("/api/transfers/upload/{token}")
    async def upload(token: str, request: Request):
        size = 0
        parts = []
        async for part in request.stream():
            size += len(part)
            require(size <= settings.max_file_mb * 1024**2, "file_too_large", "文件超过大小限制", 413)
            parts.append(part)
        return await anyio.to_thread.run_sync(lambda: service.receive_upload(token, b"".join(parts)))

    @app.get("/api/transfers/download/{token}")
    def download(token: str, inline: bool = False):
        path, name = service.resolve_download(token)
        if inline:
            from ..services.files.media import image_media_type, is_image

            require(is_image(name), "unsupported_preview", "在线原文件预览仅支持图片")
            return FileResponse(
                path, filename=name, media_type=image_media_type(name), content_disposition_type="inline"
            )
        return FileResponse(path, filename=name, media_type="application/octet-stream")

    @app.get("/")
    def index():
        if (frontend / "index.html").exists():
            return FileResponse(frontend / "index.html")
        return JSONResponse(
            {
                "message": "前端尚未构建，请在 frontend 中运行 npm install 和 npm run build",
                "api_docs": "/api/docs",
            }
        )

    if (frontend / "assets").exists():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")
