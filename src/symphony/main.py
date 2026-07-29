"""FastAPI 应用入口：装配路由、中间件与生命周期。"""

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager
from contextvars import ContextVar
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from symphony.api.deps import StoreDep, get_executor, get_store
from symphony.api.routes import (
    agents,
    auth,
    mcp_servers,
    memberships,
    orchestration,
    runs,
    skills,
    teams,
    tenants,
    tools,
    ui,
    users,
    webhook_tools,
)
from symphony.config import STATIC_DIR, settings
from symphony.core.skills import register_builtin_skills
from symphony.utils import uuid_hex

try:
    __version__ = _pkg_version("symphony-platform")
except PackageNotFoundError:  # 未安装（如直接源码运行未 uv sync）
    __version__ = "0.0.0"

# 结构化日志（JSON 行）：便于生产环境采集与检索；request_id 贯穿请求链路
_request_id: ContextVar[str] = ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log = {
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": _request_id.get(),
        }
        if record.exc_info:
            log["exc"] = self.formatException(record.exc_info)
        return json.dumps(log, ensure_ascii=False)


_handler = logging.StreamHandler()
_handler.setFormatter(JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=[_handler])
logger = logging.getLogger(__name__)


def _resolve(dep: Any) -> Any:
    """解析依赖：优先使用测试注入的 dependency_overrides，否则用生产单例。

    使 lifespan 内的初始化（建表、播种）与请求期使用同一个 store，
    避免 TestClient 场景下 lifespan 操作了生产单例、却服务测试 store 的状态错位。
    """
    getter = app.dependency_overrides.get(dep, dep)
    return getter()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时初始化存储（建表）、注册内置 skill、按需播种演示数据。"""
    if not settings.api_keys_set:
        logger.warning("API_KEYS 未配置：认证已关闭（仅开发模式应使用）")
    # fail-fast：配置不健全则启动即失败，优于运行时才暴露
    settings.require_storage_deps()
    settings.require_llm_creds()
    register_builtin_skills()
    store = _resolve(get_store)
    executor = _resolve(get_executor)
    await store.init()
    # 严格准入：先 bootstrap 首批租户（TENANTS env），确保服务就绪前租户已存在；
    # 在 seed_demo_data 之前，保证演示数据播种时 demo 租户已注册。
    from symphony.core.seed import seed_admin_from_env, seed_tenants_from_env

    await seed_tenants_from_env(store)
    # 平台超管 bootstrap：ADMIN_EMAIL/ADMIN_PASSWORD 幂等 upsert 首个 platform_admin
    await seed_admin_from_env(store)
    if settings.seed_demo_data:
        from symphony.core.seed import seed_demo_data

        await seed_demo_data(store)

    # TTL 清理后台任务：周期删除超期终态 run，防表膨胀（run_ttl_days=0 禁用）
    cleanup_task: asyncio.Task[None] | None = None
    if settings.run_ttl_days > 0:

        async def _cleanup_loop() -> None:
            while True:
                await asyncio.sleep(3600)
                try:
                    from datetime import timedelta

                    from symphony.utils import utc_now

                    before = utc_now() - timedelta(days=settings.run_ttl_days)
                    n = await store.delete_old_runs(before)
                    if n:
                        logger.info("TTL 清理删除 %d 条超期终态 run", n)
                except Exception:
                    logger.exception("TTL 清理失败")

        cleanup_task = asyncio.create_task(_cleanup_loop())

    try:
        yield
    finally:
        if cleanup_task is not None:
            cleanup_task.cancel()
            await asyncio.gather(cleanup_task, return_exceptions=True)
        shutdown = getattr(executor, "shutdown", None)
        if callable(shutdown):
            await shutdown()
        await store.dispose()
        logger.info("Symphony 已优雅关闭")


app = FastAPI(
    title="Symphony",
    description="现代化 agent 协作平台（SaaS 版）",
    version=__version__,
    lifespan=lifespan,
)

# 静态资源（控制台前端）
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _is_public_path(path: str) -> bool:
    """免认证路径：规范化尾斜杠后精确匹配，避免 /ui* 这类前缀放行未来路由。

    /docs /redoc /openapi.json 仅当 ``settings.expose_docs`` 为真时公开——
    生产环境（开启认证）建议设 ``EXPOSE_DOCS=false`` 收敛攻击面。
    """
    norm = path.rstrip("/")
    if norm in ("/health", "/health/ready", "/metrics"):
        return True
    # /auth/login 必须免认证：登录签发 session 前尚无凭证；
    # /auth/logout 与 /auth/me 由中间件先解析 Bearer token（有效则 principal=user_session
    # 放行，无效则 401），无需单独放行。
    if norm == "/auth/login":
        return True
    if norm in ("/docs", "/redoc", "/openapi.json"):
        return settings.expose_docs
    if norm == "/ui" or norm.startswith("/ui/"):
        return True
    if norm.startswith("/static/"):
        return True
    return False


def _is_docs_path(path: str) -> bool:
    """Swagger UI / ReDoc / OpenAPI 文档路径（CSP 豁免判断用）。"""
    norm = path.rstrip("/")
    return norm in ("/docs", "/redoc", "/openapi.json")


# 内容安全策略：控制台无 inline script（app.js 为外部资源），仅内联 style
# 属性需要 'unsafe-inline'（style-src）。frame-ancestors 'none' 与 X-Frame-Options
# 双保险防点击劫持。connect-src 'self' 锁死 fetch 目标，杜绝外发数据。
_CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
        "form-action 'self'",
    ]
)


@app.middleware("http")
async def authenticate(request: Request, call_next):
    """统一 Principal 解析：API key / admin key / Bearer token / 开发模式。

    由 ``resolve_principal_async`` 把请求来源解析为 Principal 写入
    ``request.state.principal``，权限依赖（deps）从 principal 派生访问决策。
    保留 L1 的 X-Tenant-ID 绑定一致性恒定时间校验（防 key 改 header 跨租户越权）。
    """
    from symphony.core.auth import resolve_principal_async

    headers = {k.lower(): v for k, v in request.headers.items()}
    store = _resolve(get_store)
    principal = await resolve_principal_async(headers, store, settings)
    request.state.principal = principal

    # 认证开启且未认证（非开发模式 + 无有效凭证）→ 保护非公开路径
    if (settings.api_keys_set or settings.admin_api_keys_set) and not _is_public_path(
        request.url.path
    ):
        if principal.kind == "anonymous_dev" and principal.user is None:
            return JSONResponse(status_code=401, content={"detail": "authentication required"})

    # 租户级 key 的 X-Tenant-ID 绑定一致性（沿用 L1 逻辑，恒定时间比较防时序攻击）
    if principal.kind == "api_key":
        if principal.tenant_scope is None:
            # 未绑定租户的裸 key 默认拒绝（防"裸 key 泄露即超级权限"），
            # 需显式 ``ALLOW_UNBOUND_KEY=1`` 才放行（兼容旧模式）
            if not settings.allow_unbound_key:
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": "unbound API key not allowed; bind it to a tenant (key:tenant)"
                    },
                )
        else:
            request_tenant = request.headers.get("X-Tenant-ID", "")
            if request_tenant and not hmac.compare_digest(request_tenant, principal.tenant_scope):
                return JSONResponse(
                    status_code=403,
                    content={"detail": f"API key not authorized for tenant '{request_tenant}'"},
                )
    return await call_next(request)


@app.middleware("http")
async def observability(request: Request, call_next):
    """注入 request_id（贯穿日志与响应头）+ 附加安全响应头。"""
    request_id = request.headers.get("X-Request-ID") or uuid_hex()
    _request_id.set(request_id)
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    # 安全响应头（对静态资源与 API 均有益）
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # HSTS：浏览器仅在 https 响应上采纳，本地 http 开发不受影响；
    # 生产（反代终结 TLS）强制 https 续期 1 年。
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    # 控制台无需摄像头/麦克风/定位等浏览器能力，一律禁用。
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    # CSP 仅保护 HTML 控制台（无 inline script）；Swagger UI 依赖 CDN + inline
    # script，故 /docs /redoc /openapi.json 豁免——生产建议 EXPOSE_DOCS=false。
    if not _is_docs_path(request.url.path):
        response.headers["Content-Security-Policy"] = _CSP
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """兜底：未捕获异常 → 500，记录 request_id 便于排查，不泄露内部细节。"""
    request_id = getattr(request.state, "request_id", "-")
    logger.exception("unhandled error request_id=%s", request_id)
    return JSONResponse(
        status_code=500,
        content={"detail": "internal server error", "request_id": request_id},
    )


@app.get("/health", tags=["meta"])
async def health() -> dict[str, str]:
    """健康检查（liveness），附带版本、LLM 模式与认证状态便于排查。"""
    return {
        "status": "ok",
        "version": __version__,
        "llm_mode": settings.llm_mode,
        "storage": settings.storage_backend,
        "auth_enabled": "on" if (settings.api_keys_set or settings.admin_api_keys_set) else "off",
    }


@app.get("/metrics", tags=["meta"])
async def metrics(store: StoreDep) -> dict[str, dict[str, int]]:
    """运维指标：全局 run 计数按 status 聚合（免认证，供 Prometheus/Grafana 抓取）。"""
    return {"runs_by_status": await store.count_runs_by_status()}


@app.get("/health/ready", tags=["meta"])
async def health_ready(store: StoreDep) -> JSONResponse:
    """就绪探活（readiness）：实际探测 store 连接与 LLM 配置，整体不就绪返回 503。

    供编排系统（K8s / 负载均衡）区分“服务起不来”与“依赖未就绪”：
    - store：轻量查询验证 DB 连接可用；
    - llm：校验所选模式的凭证完备（不发起真实调用）。
    """
    checks: dict[str, str] = {}
    try:
        await store.list_agents("__readiness__")  # 租户不存在返回空，验证连接
        checks["store"] = "ok"
    except Exception as exc:  # pragma: no cover - 依赖故障路径
        checks["store"] = f"error: {type(exc).__name__}"
    try:
        settings.require_llm_creds()
        checks["llm"] = "ok"
    except ValueError as exc:
        checks["llm"] = f"misconfigured: {exc}"
    ready = all(v == "ok" for v in checks.values())
    return JSONResponse(
        status_code=200 if ready else 503, content={"ready": ready, "checks": checks}
    )


app.include_router(agents.router)
app.include_router(runs.router)
app.include_router(teams.router)
app.include_router(orchestration.router)
app.include_router(skills.router)
app.include_router(tools.router)
app.include_router(mcp_servers.router)
app.include_router(webhook_tools.router)
app.include_router(tenants.router)
app.include_router(users.router)
app.include_router(memberships.router)
app.include_router(auth.router)
app.include_router(ui.router)


def run() -> None:
    """控制台入口（``symphony`` 命令）：编程式启动 uvicorn，读 settings.host/port。

    供 ``[project.scripts]`` 与 ``python -m symphony`` 复用；生产部署仍推荐
    直接 ``uvicorn symphony.main:app --host 0.0.0.0 --port 8000`` 以获得调优旋钮。
    """
    import uvicorn

    uvicorn.run(
        "symphony.main:app",
        host=settings.host,
        port=settings.port,
        log_config=None,  # 复用应用层 JSON 日志（main 模块已配置 basicConfig）
    )
