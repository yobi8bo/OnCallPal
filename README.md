# OnCallPal

OnCallPal 是面向运维团队的通用智能排障平台。平台以告警、故障描述和报错日志为入口，按故障上下文选择只读工具，收集证据并生成可追溯的诊断报告。目标场景覆盖主机、应用服务、数据库、中间件、网络和容器环境。

当前已提供统一工作台、登录与权限管理、流式诊断和会话恢复。自动取证已接入 Kubernetes Pod 事件及其离线样例。

## 本地开发

安装 Docker 和 Docker Compose。在仓库根目录复制环境配置，填写登录账号与密码后即可启动开发环境。

```bash
cp .env.example .env
# 在 .env 中填写 ONCALLPAL_PASSWORD，再启动
docker compose up
```

首次启动时，容器会拉取镜像并安装依赖。浏览器打开 http://127.0.0.1:5173 登录工作台。以下命令可检查前端代理、后端、数据库和样例工具的连通性。

```bash
curl --fail-with-body http://127.0.0.1:5173/api/health
```

预期返回 HTTP 200，响应中的 `status` 和 `postgres` 均为 `ok`，`mcp_sample.reason` 为 `OOMKilled`。数据库或样例工具检查失败时，接口返回 HTTP 503。

前端端口仅绑定本机，可在 `.env` 中调整 `FRONTEND_PORT`。PostgreSQL 通过 Compose 内部网络访问，后端和 Adminer 均连接 `postgres:5432`。样例 MCP 工具返回固定数据，数据库密码示例用于本地开发。

Adminer 默认在本机的 `http://127.0.0.1:8080` 提供数据库管理页面，可在 `.env` 中调整 `ADMINER_PORT`。登录时选择 PostgreSQL，服务器填 `postgres`，数据库和用户名均填 `oncallpal`，密码使用 `.env` 中的 `POSTGRES_PASSWORD`。

Compose 会在 PostgreSQL 就绪后运行 `migrate`，迁移成功后才启动后端。首次接入已有库时，Alembic 会核对原有应用表并登记版本。空库会从第一版迁移开始建表。LangGraph 检查点仍使用自身的迁移机制。

单独执行或检查应用迁移时，在仓库根目录运行：

```bash
docker compose run --rm migrate
docker compose run --rm migrate uv run --locked alembic current
```

直接启动后端时，先在 `backend/` 目录使用同一套 `PG*` 连接变量运行 `uv run alembic upgrade head`。

前端使用 Vue Router 的 History 模式。单独部署 `frontend/dist` 时，将前端路由回退到 `index.html`，并将 `/api/` 继续代理到后端。

- [V1.0 开发需求与首批数据源](docs/2.ops-copilot-v1-requirements.md)
- [V1.0 架构设计](docs/1.ops-copilot-v1-architecture.md)

## 工作台登录

首次启动时，在仓库根目录的 `.env` 配置 `ONCALLPAL_USERNAME` 和 `ONCALLPAL_PASSWORD`。空用户库会用这两个值创建首个管理员；后续登录读取 PostgreSQL 中的账号和密码哈希。修改环境变量不会重置已创建的账号。本地直接运行后端时，可在启动终端导出这两个变量，或使用 `uv run --env-file ../.env uvicorn app.main:app` 加载配置。

管理员可在用户管理页创建账号、分配管理员或值班员角色，并启停其他账号。值班员只能使用排障工作台。两种角色都只能查看和继续自己的排障会话。首次升级时，已有会话归入初始化管理员。登录会话保存在 PostgreSQL，有效期 8 小时；停用账号或主动退出会立即撤销对应登录会话。

## 模型配置

后端使用支持工具调用和流式输出的 OpenAI 兼容 Chat Completions API。

| 环境变量 | 用途 |
| --- | --- |
| `OPENAI_MODEL` | 服务提供的模型名 |
| `OPENAI_API_KEY` | 模型服务的 API 密钥 |
| `OPENAI_BASE_URL` | 可选。兼容服务的 API 根地址，通常以 `/v1` 结尾。留空使用 OpenAI 默认地址 |

直接运行后端时，将这些变量导出到启动 Uvicorn 的终端，并沿用现有的 PostgreSQL 和 MCP 连接变量。使用上述 Compose 配置时，在根目录的 `.env` 中填写。未填写模型名或密钥时，健康检查仍可使用，提交排障会提示补齐配置。

## 样例排障验收

1. 在工作台提交「demo 命名空间的 orders-demo Pod 反复重启」。
2. 确认工具步骤完成，报告引用 `OOMKilled` 并列出待验证的内存指标和日志。
3. 刷新当前页面，确认报告恢复，再追问「哪条证据支持这个判断？」。报告应引用上一轮保存的事件。
4. 新建会话，提交其他 Pod 的告警。预期模型说明样例无法提供该 Pod 的证据。
5. 停止样例 MCP 服务后新建会话，再提交同一告警。页面应显示工具失败和证据不足，并允许再次提交。

LangGraph 由模型选择是否查询固定 MCP 样例事件，并使用模型生成报告。点击工作台的「历史会话」可按最近更新时间查看自己的会话，点击条目后可继续追问。也可通过 URL 中的 `thread_id` 恢复会话。历史与证据保存在 PostgreSQL 检查点内。聊天和会话查询接口要求登录。

## 测试集群的 Pod 事件

默认工作台使用固定样例。真实事件联调时，选择一个已有事件的测试 Pod。以下示例使用 `oncallpal-test` 命名空间，请按实际环境调整。

1. 在目标测试集群中准备对应命名空间和专用只读身份。可参考 [RBAC 示例](mcp_servers/k8s_mcp/rbac-example.yml)，该身份只有该命名空间的 Pod 读取和 Event 列表权限。由集群管理员为它提供独立的 kubeconfig。
2. 在仓库根目录的一个终端启动 MCP，确保 kubeconfig 的当前上下文指向目标测试集群并使用该只读身份。

   ```bash
   export K8S_NAMESPACE=oncallpal-test
   export K8S_KUBECONFIG=/path/to/test-reader.kubeconfig
   cd mcp_servers/k8s_mcp
   uv run fastmcp run server.py:mcp --transport http --host 127.0.0.1 --port 8001
   ```

3. 在后端启动终端设置 `K8S_NAMESPACE=oncallpal-test` 和 `MCP_URL=http://127.0.0.1:8001/mcp`，沿用已有 PostgreSQL 和模型环境变量，重启后端。退出集群模式时，从后端环境移除 `K8S_NAMESPACE` 并重启。
4. 在工作台新建会话，提交包含准确命名空间与 Pod 名的告警。确认工具卡片展示实际入参和事件条数，报告引用预期事件。再验证不存在的 Pod、无事件的 Pod，以及未授权命名空间的查询结果。

查询限定当前 Pod UID，最多返回一页 20 条事件。结果带截断标记，消息最多 500 字符。事件摘要会作为证据发送给配置的模型服务。本阶段使用经过授权的测试集群数据。切换目标集群后，从新会话开始验收。
