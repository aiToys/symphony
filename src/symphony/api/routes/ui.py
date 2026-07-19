"""内置 Web 控制台入口。"""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from symphony.config import STATIC_DIR

router = APIRouter(tags=["ui"])


@router.get("/ui", response_class=HTMLResponse)
async def ui() -> HTMLResponse:
    """内置控制台（免认证，便于本地使用）。"""
    return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
