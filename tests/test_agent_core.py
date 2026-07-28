"""core/agent.py 的 run_agent / stream_agent 边界行为测试。"""

from langgraph.errors import GraphRecursionError

from symphony.core.agent import run_agent, stream_agent


class _LoopAgent:
    """模拟递归触顶的 agent：ainvoke / astream 均抛 GraphRecursionError。"""

    async def ainvoke(self, *a, **kw):
        raise GraphRecursionError("recursion limit reached")

    async def astream(self, *a, **kw):
        if False:  # noqa:pylint —— 使函数成为 async generator
            yield
        raise GraphRecursionError("recursion limit reached")


async def test_run_agent_recursion_returns_error_not_raise():
    """递归触顶时优雅降级为错误输出，不向上抛（避免 run 500）。"""
    output, steps, usage = await run_agent(_LoopAgent(), "hi", "t1")
    assert "递归" in output
    assert steps == []
    assert usage["total_tokens"] == 0


async def test_stream_agent_recursion_yields_error_then_ends():
    """流式递归触顶：yield 错误信息后正常结束。"""
    chunks = [c async for c in stream_agent(_LoopAgent(), "hi", "t1")]
    assert any("递归" in c for c in chunks)


async def test_run_team_recursion_degrades_gracefully():
    """team supervisor 递归触顶（反复委派不收敛）优雅降级，不抛 500。"""
    from langgraph.errors import GraphRecursionError

    from symphony.core.team import run_team

    class LoopTeam:
        async def ainvoke(self, *a, **kw):
            raise GraphRecursionError("recursion limit reached")

    output, steps, usage = await run_team(LoopTeam(), "hi", "t1")
    assert "递归" in output
    assert steps == []
    assert usage["total_tokens"] == 0
