"""内置工具只读列表路由。

列出 ``core.tools.TOOL_REGISTRY`` 中预置的工具（calculator / echo 等），
供前端「工具」页内置工具分区展示与 Agent 表单多选。内置工具按名引用，
无需建表（区别于 MCP server / webhook 工具的独立资源）。
"""

from fastapi import APIRouter

from symphony.api.schemas import BuiltinTool
from symphony.core.tools import TOOL_REGISTRY

router = APIRouter(prefix="/tools", tags=["tools"])


@router.get("", response_model=list[BuiltinTool])
async def list_builtin_tools() -> list[BuiltinTool]:
    """列出所有内置工具（name + description，只读）。"""
    return [
        BuiltinTool(name=t.name, description=t.description or "") for t in TOOL_REGISTRY.values()
    ]
