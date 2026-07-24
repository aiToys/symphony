# 示例

独立可跑的最小用例，均使用 mock 模型，零配置。

| 脚本 | 说明 |
| --- | --- |
| `single_agent.py` | 最小单 agent ReAct 闭环（calculator 工具调用） |
| `pipeline.py` | 多 agent 串行协作（摘要 → 写作） |
| `mcp_agent.py` | 注册 MCP Server 资源并挂载到 agent（需服务在跑） |
| `webhook_tool.py` | 注册 Webhook 工具资源并挂载到 agent（需服务在跑） |
| `consume_sse.py` | HTTP 客户端消费 SSE 流式输出（需服务在跑） |

运行：

```bash
uv run python examples/single_agent.py
uv run python examples/pipeline.py

# 以下示例需先起服务
uv run uvicorn symphony.main:app --port 8000 &
uv run python examples/mcp_agent.py
uv run python examples/webhook_tool.py
uv run python examples/consume_sse.py
```
