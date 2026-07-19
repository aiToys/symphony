"""FastAPI 应用入口：装配路由、中间件与生命周期。"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from symphony.api.deps import get_store
from symphony.api.routes import agents, orchestration, runs, skills, teams, ui
from symphony.config import STATIC_DIR, settings
from symphony.core.skills import register_builtin_skills

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时初始化存储（如 SQLite/Postgres 建表）并注册代码内置 skill。"""
    register_builtin_skills()
    store = get_store()
    await store.init()
    yield


app = FastAPI(
    title="Symphony",
    description="现代化 agent 协作平台（SaaS 版）",
    version="0.1.0",
    lifespan=lifespan,
)

# 静态资源（控制台前端）
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# 免认证路径：健康检查、API 文档、内置 UI、静态资源
_AUTH_WHITELIST = ("/health", "/docs", "/openapi.json", "/redoc", "/ui", "/ui/")


@app.middleware("http")
async def authenticate(request: Request, call_next):
    """API Key 认证：未配置 key 时关闭（开发模式）；否则校验 X-API-Key。"""
    if not settings.api_keys_set:
        return await call_next(request)
    path = request.url.path
    if path in _AUTH_WHITELIST or path.startswith("/ui") or path.startswith("/static"):
        return await call_next(request)
    api_key = request.headers.get("X-API-Key", "")
    if api_key not in settings.api_keys_set:
        return JSONResponse(
            status_code=401, content={"detail": "invalid or missing API key"}
        )
    return await call_next(request)


@app.get("/health", tags=["meta"])
async def health() -> dict[str, str]:
    """健康检查，附带当前 LLM 模式与认证状态便于排查。"""
    return {
        "status": "ok",
        "llm_mode": settings.llm_mode,
        "storage": settings.storage_backend,
        "auth_enabled": "on" if settings.api_keys_set else "off",
    }


app.include_router(agents.router)
app.include_router(runs.router)
app.include_router(teams.router)
app.include_router(orchestration.router)
app.include_router(skills.router)
app.include_router(ui.router)
