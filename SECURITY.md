# 安全策略

## 支持的版本

Symphony 处于早期开发阶段（0.x），安全修复仅针对最新的 `main`。

| 版本 | 支持安全修复 |
| --- | ----------- |
| 0.x | ✅ 最新 main |

## 报告漏洞

**请勿在公开 issue 中提交安全漏洞。** 我们鼓励负责任披露：

1. 私下发送邮件至项目维护者（在 GitHub 个人主页查找邮箱），或
2. 使用 GitHub 的 [Security Advisory](https://github.com/aitoys/symphony/security/advisories/new) 私密报告。

报告请包含：
- 问题概述与影响范围
- 复现步骤（最小可复现示例最佳）
- 受影响的版本 / 配置
- 建议的修复方向（可选）

我们会在 **72 小时内**确认收到，并在修复后公开致谢（除非你希望匿名）。

## 安全相关特性

Symphony 内置以下机制，部署时请正确配置：

- **多租户行级隔离**：复合主键 `(tenant_id, id)`，DB 层强制隔离。
- **API Key 认证**：`API_KEYS` 启用；建议使用 `key:tenant` 绑定形式。
- **未绑定 key 默认拒绝**：裸 key（无 `:tenant`）默认被拒，需显式 `ALLOW_UNBOUND_KEY=1` 才放行——防止"裸 key 泄露即超级权限"。
- **生产收敛攻击面**：生产环境设 `EXPOSE_DOCS=false` 关闭 `/docs` `/redoc` `/openapi.json`。
- **时序攻击防护**：API Key 与租户绑定校验均使用 `hmac.compare_digest` 恒定时间比较。
- **输入校验**：所有写入接口对长度 / 字符集 / 体积设上限，防 DoS 与天价 LLM 账单。

## 部署建议

- 生产使用 `STORAGE_BACKEND=postgres`，禁用 `SEED_DEMO_DATA`。
- 前置反向代理（nginx / Caddy）启用 TLS 与速率限制。
- 最小权限：每个消费方分配独立 `key:tenant`，避免裸 key。
