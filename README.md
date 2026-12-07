# OnCallPal

面向值班运维人员的只读排障助手。当前骨架包含 Vue 工作台、FastAPI 后端、PostgreSQL 和独立的 FastMCP 样例服务。

## 本地开发

安装 Docker 和 Docker Compose。在仓库根目录执行以下命令可以启动开发环境。

```bash
cp .env.example .env
docker compose up
```

首次启动时，容器会拉取镜像并安装依赖。浏览器打开 http://127.0.0.1:5173 查看连接状态。以下命令可检查前端代理、后端、数据库和样例工具的连通性。

```bash
curl --fail-with-body http://127.0.0.1:5173/api/health
```

预期返回 HTTP 200，响应中的 `status` 和 `postgres` 均为 `ok`，`mcp_sample.reason` 为 `OOMKilled`。数据库或样例工具检查失败时，接口返回 HTTP 503。

默认仅在本机发布前端端口。可在 `.env` 中调整 `FRONTEND_PORT`。样例 MCP 工具返回固定数据，数据库密码示例用于本地开发。

- [V1.0 开发需求](docs/2.ops-copilot-v1-requirements.md)
- [架构设计](docs/1.ops-copilot-v1-architecture.md)

## 样例排障验收

1. 在工作台提交「demo 命名空间的 orders-demo Pod 反复重启」。
2. 确认工具步骤完成，报告引用 `OOMKilled` 并列出待验证的内存指标和日志。
3. 刷新当前页面，确认报告恢复，再追问「哪条证据支持这个判断？」。报告应引用上一轮保存的事件。
4. 停止样例 MCP 服务后新建会话，再提交同一告警。页面应显示工具失败和证据不足，并允许再次提交。

样例报告由 LangGraph 根据固定事件生成。会话通过 URL 中的 `thread_id` 恢复，历史与证据保存在 PostgreSQL 检查点内。此阶段面向本机联调，聊天和会话查询接口尚未接入用户鉴权。
