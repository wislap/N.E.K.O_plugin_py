# N.E.KO 插件市场后端

基于 FastAPI + SQLAlchemy 构建的插件市场后端 API，支持 SQLite 与
PostgreSQL、可追踪的人工审核和 EC 代码签名。

## 技术栈

- **FastAPI**: 现代、高性能的 Python Web 框架
- **SQLAlchemy 2.0**: ORM 数据库工具
- **SQLite / PostgreSQL**: SQLite 用于轻量开发与既有部署，PostgreSQL 用于生产迁移目标
- **Pydantic**: 数据验证和序列化
- **Ory Hydra/Kratos**: OAuth2/OIDC 身份认证（本地 PoC）
- **GitHub API**: 拉取仓库代码
- **ECDSA (P-256)**: 椭圆曲线数字签名

## 项目结构

```
.
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI 应用入口
│   ├── core/                # 核心配置
│   │   ├── config.py        # 应用配置
│   │   ├── database.py      # 数据库连接
│   │   ├── security.py      # Ory bearer token 认证
│   │   └── crypto.py        # EC 签名加密
│   ├── models/              # 数据模型
│   │   ├── plugin.py        # 插件模型
│   │   ├── category.py      # 分类模型
│   │   ├── user.py          # 用户模型
│   │   ├── review.py        # 评论/评分模型
│   │   ├── version.py       # 版本模型
│   │   ├── plugin_category.py  # 插件-分类关联表
│   │   ├── plugin_review.py    # 插件审核记录
│   │   └── plugin_signature.py # 插件签名记录
│   ├── schemas/             # Pydantic 数据模型
│   ├── services/            # 业务逻辑层
│   │   ├── plugin_service.py
│   │   ├── category_service.py
│   │   ├── review_service.py
│   │   ├── version_service.py
│   │   ├── github_service.py
│   │   ├── submission_review_service.py
│   │   └── signature_service.py  # 签名服务
│   └── routers/             # API 路由
│       ├── auth.py
│       ├── plugins.py
│       ├── categories.py
│       ├── users.py
│       ├── reviews.py
│       ├── versions.py
│       ├── plugin_reviews.py
│       └── signatures.py      # 签名路由
├── pyproject.toml       # Python 项目依赖和测试配置
├── uv.lock              # uv 锁文件
├── requirements.txt     # 旧 pip 工作流兼容文件
└── README.md
```

## 快速启动

项目分为后端 FastAPI 和前端 Vite/React 两部分。以下命令都从项目根目录执行，除非特别说明。

### 1. 准备后端环境

推荐使用 `uv`：

```bash
cd /home/yun_wan/python_programe/neko_plugin_market/N.E.K.O_plugin_py
uv sync --dev
```

也可以使用旧的 `pip + requirements.txt` 工作流：

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. 配置后端环境变量

复制模板：

```bash
cp .env.example .env
```

本地开发可保留：

```env
ENVIRONMENT=development
DATABASE_URL=sqlite+aiosqlite:///./plugin_market.db
```

生产环境必须设置高强度 `SECRET_KEY`，不能依赖开发模式自动生成。

### 3. 启动后端

```bash
ENVIRONMENT=development uv run uvicorn app.main:app --reload

# 如需局域网访问
ENVIRONMENT=development uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

注意：必须在项目根目录 `N.E.K.O_plugin_py` 执行，不要在 `app/` 目录里执行。

启动后访问：

- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc
- Health: http://localhost:8000/health

### 4. 初始化默认分区

后端启动时会自动创建数据库表。如需初始化默认分区：

```bash
ENVIRONMENT=development uv run python init_data.py
```

### 5. 启动前端

```bash
cd NEKO_Plugins_Market
cp .env.example .env.local
npm ci --include=dev
npm run dev
```

前端统一使用 `package-lock.json` 和 `npm@11.18.0`。`pnpm-lock.yaml` 不再作为安装来源，避免两套解析结果产生依赖漂移。SDK 来源、Auth commit、契约版本和 tarball 校验值记录在 `.local-packages/neko-auth-client.lock.json`。

Market 的 `Auth SDK integration` workflow 从公开仓库 `Project-N-E-K-O/neko-auth-client` 的固定 commit 重建 SDK，不需要跨仓 Secret。

前端默认地址：

- http://localhost:5173/
- 管理后台入口：http://localhost:5173/#/admin/login

### 6. 运行测试

后端测试使用隔离的内存或临时文件 SQLite，不会修改本地
`plugin_market.db`：

```bash
cd /home/yun_wan/python_programe/neko_plugin_market/N.E.K.O_plugin_py
ENVIRONMENT=development uv run pytest
```

前端构建检查：

```bash
cd NEKO_Plugins_Market
npm run build
```

真实数据库与登录、投稿、审核、插件下载关键链路使用独立的临时 SQLite
数据库，并强制启动自己的 Market 前后端进程：

```bash
scripts/test_critical_flows.sh
```

该测试需要 GitHub token 和专用的 Auth 开发环境。Auth 全局准备会重建固定的
E2E 身份、更新 Hydra client，并授予测试 owner；不要指向共享或生产 Auth
控制面。若 8000 或 5173 已被占用，测试会明确失败，不会复用未知服务。

完整浏览器 E2E 也使用临时 SQLite 数据库，并串行占用共享 Auth 环境
和本地端口。默认先用真实 GitHub 跑登录、投稿、驳回修订、审批发布与
插件下载全链路，再用本地 GitHub 边界故障注入验证 404、429 和超时恢复：

```bash
scripts/test_all_e2e.sh

# 仅跑一个用例或文件
scripts/test_all_e2e.sh e2e/submission-approval-publish.spec.ts
```

脚本会尝试从环境、Auth 容器和 `gh auth token` 发现所需 token；也可在
前端目录执行 `npm run test:e2e:isolated` 运行同一入口。

从部署服务器检查 GitHub、API、Raw、Codeload 和资产域名的 DNS、TCP、TLS
及 HTTP 稳定性，并在本地保留 JSON 报告：

```bash
MARKET_NETWORK_SSH_TARGET=user@server scripts/test_cloud_github_network.sh
```

默认对六个域名各执行 10 轮，并发探测；探针退出码 10–14 分别表示 DNS、连接、
TLS、HTTP、混合或间歇性失败，退出码 2 表示内部错误或无结果。其他非零状态
还可能来自参数或 SSH 错误。报告写入忽略版本控制的
`network-test-results/`。

要进一步验证 GitHub Release 重定向和完整插件包下载，使用固定资产 ID、
字节数和 SHA-256 执行不可变包探针：

```bash
MARKET_NETWORK_SSH_TARGET=user@server scripts/test_cloud_github_package.sh
```

默认从部署服务器下载 3 轮完整包；任一轮出现网络、HTTP、长度或校验和
异常都会以非零状态退出，并把 JSON 证据写入同一报告目录。

### 7. Docker Compose 开发环境

项目提供开发版 Compose，可以替代手动启动 `uvicorn` 和 `npm run dev`：

```bash
cd /home/yun_wan/python_programe/neko_plugin_market/N.E.K.O_plugin_py
scripts/dev_compose.sh up
```

启动后访问：

- 前端：http://localhost:5173/
- 后端：http://localhost:8000/
- API 文档：http://localhost:8000/docs

后台运行、查看日志、停止：

```bash
scripts/dev_compose.sh up-d
scripts/dev_compose.sh logs
scripts/dev_compose.sh down
```

如果要清掉开发容器数据库 volume 后重新启动：

```bash
scripts/dev_compose.sh reset
```

Compose 会将 SQLite 数据库保存到 `backend_data` volume：

```env
DATABASE_URL=sqlite+aiosqlite:////data/plugin_market.db
```

前端容器内会使用：

```env
VITE_API_BASE_URL=http://localhost:8000/api/v1
```

### 8. Docker Compose 生产环境

生产环境请使用 `docker-compose.prod.yml`，不要直接使用开发版 Compose：

```bash
cp .env.production.example .env.production
# 编辑 SECRET_KEY / 域名 / Auth 资源端点 / 内部 token
scripts/prod_compose.sh up
```

生产版包含：

- Caddy 反向代理与 TLS；
- Vite 静态构建 + nginx；
- FastAPI 后端生产启动；
- Alembic 一次性迁移任务；
- SQLite `/data/plugin_market.db` 持久 volume；
- 独立 GitHub Actions 验证 worker（仅共享 Market 数据卷）；
- 在线备份 profile。

`review-worker` 不挂载 Docker socket 或投稿目录，只需配置可读取公开仓库
Actions 元数据的 `GITHUB_TOKEN`（私有仓库则需相应读取权限）。

在线备份：

```bash
scripts/prod_compose.sh backup
```

更多细节见 `docs/production-deploy.md`。

### 常见问题

#### `ModuleNotFoundError: No module named 'app'`

说明启动命令在错误目录执行。请回到项目根目录：

```bash
cd /home/yun_wan/python_programe/neko_plugin_market/N.E.K.O_plugin_py
ENVIRONMENT=development uv run uvicorn app.main:app --reload
```

#### `email-validator is not installed`

请重新安装依赖：

```bash
uv sync --dev
```

#### 前端无法访问后端 API

检查 `NEKO_Plugins_Market/.env.local`：

```env
VITE_API_BASE_URL=http://localhost:8000/api/v1
```

## API 接口概览

### 认证

| 方法 | 路径 | 描述 |
|------|------|------|
| POST | `/api/v1/auth/register` | 用户注册 |
| POST | `/api/v1/auth/login` | 用户登录 |
| POST | `/api/v1/auth/refresh` | 刷新令牌 |
| GET | `/api/v1/auth/me` | 获取当前用户信息 |
| POST | `/api/v1/auth/logout` | 用户登出 |

### 插件管理

| 方法 | 路径 | 描述 | 认证 |
|------|------|------|------|
| GET | `/api/v1/plugins` | 获取插件列表 | 否 |
| GET | `/api/v1/plugins/featured` | 获取推荐插件 | 否 |
| GET | `/api/v1/plugins/popular` | 获取热门插件 | 否 |
| GET | `/api/v1/plugins/newest` | 获取最新插件 | 否 |
| GET | `/api/v1/plugins/{id}` | 获取插件详情 | 否 |
| GET | `/api/v1/plugins/slug/{slug}` | 通过 slug 获取插件 | 否 |
| POST | `/api/v1/plugins` | 创建插件 | 是 |
| PUT | `/api/v1/plugins/{id}` | 更新插件 | 是（所有者/管理员） |
| DELETE | `/api/v1/plugins/{id}` | 删除插件 | 是（所有者/管理员） |
| POST | `/api/v1/plugins/{id}/download` | 记录下载 | 否 |

### 作者资料

| 方法 | 路径 | 描述 | 认证 |
|------|------|------|------|
| GET | `/api/v1/authors/{id}` | 获取有公开插件的作者资料与统计 | 否 |
| GET | `/api/v1/authors/{id}/plugins` | 分页获取作者的公开插件 | 否 |

### 插件投稿与审核

| 方法 | 路径 | 描述 | 认证 |
|------|------|------|------|
| POST | `/api/v1/review/submissions/drafts` | 创建投稿草稿 | 是 |
| PUT | `/api/v1/review/submissions/{id}/draft` | 更新投稿草稿 | 是（所有者） |
| POST | `/api/v1/review/submissions/{id}/submit` | 正式提交审核 | 是（所有者） |
| POST | `/api/v1/review/submissions/{id}/revision` | 提交新的审核快照 | 是（所有者） |
| GET | `/api/v1/review/submissions/mine` | 查看自己的投稿 | 是 |
| GET | `/api/v1/review/submissions/{id}` | 查看投稿详情与审核历史 | 是（所有者/审核员） |
| POST | `/api/v1/admin/review/submissions/{id}/start` | 开始人工审核 | 是（审核员） |
| GET | `/api/v1/admin/review/submissions/{id}/snapshots/{snapshot_id}/evidence` | 查看绑定快照的自动审核证据 | 是（审核员） |
| GET | `/api/v1/admin/review/submissions/{id}/snapshots/{snapshot_id}/check-matrix` | 查看当前快照逐项检查状态与门禁策略 | 是（审核员） |
| POST | `/api/v1/admin/review/submissions/{id}/snapshots/{snapshot_id}/jobs` | 手动运行或重新运行自动审核 | 是（审核员） |
| POST | `/api/v1/admin/review/submissions/{id}/snapshots/{snapshot_id}/checks/{check_id}/jobs` | 独立运行或重新运行指定检查 | 是（审核员） |
| GET | `/api/v1/admin/review/submissions/{id}/snapshots/{snapshot_id}/jobs` | 查看自动审核任务状态 | 是（审核员） |
| GET | `/api/v1/admin/review/submissions/{id}/approval-gate` | 查看当前快照的统一审核门禁 | 是（审核员） |
| POST | `/api/v1/admin/review/evidence/{run_id}/waiver` | 带理由豁免当前失败的纯 Ruff 结果 | 是（审核员） |
| DELETE | `/api/v1/admin/review/evidence/{run_id}/waiver` | 撤销当前 Ruff 结果豁免 | 是（审核员） |
| POST | `/api/v1/admin/review/cases/{id}/comments` | 添加结构化审核意见 | 是（审核员） |
| POST | `/api/v1/admin/review/cases/{id}/approve` | 通过审核 | 是（审核员） |
| POST | `/api/v1/admin/review/cases/{id}/reject` | 驳回审核 | 是（审核员） |

### 代码签名

#### 公钥管理（管理员）

| 方法 | 路径 | 描述 | 认证 |
|------|------|------|------|
| POST | `/api/v1/signatures/admin/keys` | 创建密钥对 | 管理员 |

#### 公钥查询（公开）

| 方法 | 路径 | 描述 | 认证 |
|------|------|------|------|
| GET | `/api/v1/signatures/public-keys` | 获取所有公钥 | 否 |
| GET | `/api/v1/signatures/public-keys/default` | 获取默认公钥 | 否 |

#### 插件签名（管理员）

| 方法 | 路径 | 描述 | 认证 |
|------|------|------|------|
| POST | `/api/v1/signatures/plugins/{id}/sign` | 生成代码签名 | 管理员 |
| GET | `/api/v1/signatures/plugins/{id}/signatures` | 获取签名列表 | 是 |
| GET | `/api/v1/signatures/plugins/{id}/signatures/{version}` | 获取版本签名 | 是 |
| POST | `/api/v1/signatures/admin/signatures/{id}/revoke` | 撤销签名 | 管理员 |

#### 签名校验（公开）

| 方法 | 路径 | 描述 | 认证 |
|------|------|------|------|
| POST | `/api/v1/signatures/verify` | 完整签名验证 | 否 |
| POST | `/api/v1/signatures/verify-simple` | 简化哈希验证 | 否 |

## 插件审核流程

### 审核阶段

```
draft → submitted → in_review → closed
           ↑             │
           └── revision ─┘
```

### 审核步骤

1. 投稿者创建草稿并提交 GitHub 仓库和插件元数据；启用自动入队时，Market 在正式提交前通过 GitHub 解析并锁定完整 commit。
2. 审核员开启审核案件，按严重程度和目标区域添加结构化意见。
3. 投稿者处理意见后可以提交新的快照；旧的开放审核案件会保留在历史中并标记为被取代。
4. Market 会读取当前快照对应 commit 的标准 `plugin.verify` 状态。仓库未提供、停用了标准 Workflow，或读取周期结束后当前 commit 仍无运行结果时，申请明确标记为“未自动验证”并降级为人工审核，不因此阻止审核员通过；Workflow 正在运行或仍处于有限轮询期时继续等待，实际运行失败、证据损坏或属于旧 commit 的结果仍会阻止通过。
5. 未解决的 Critical 人工意见会阻止通过；Major 人工意见只能在填写理由后明确例外通过。
6. 审核通过后创建或更新可发布的插件记录，驳回和重新打开操作均保留事件历史。

当前版本以人工审核员作出最终结论，并通过统一审核门禁组合检查矩阵与人工审核意见。生产 catalog 注册 `plugin.verify`：插件仓库可以在 `.github/workflows/verify.yml` 中调用 N.E.K.O 的可复用验证 workflow，在 GitHub Actions 中执行 Ruff、CLI 契约检查和构建。Market worker 只通过 GitHub API 查询精确 commit 的标准 workflow run，并把结果写成不可变 evidence；不会 checkout 投稿仓库、运行 Ruff 或挂载 Docker socket。缺少、停用该 Workflow，或当前 commit 在有限轮询后仍未运行时进入带警告的人工审核；明确的 GitHub 瞬时故障会在同一任务上有限重试，默认最多尝试 10 次、间隔 60 秒。历史 `python.ruff` evidence 保留但不再是当前门禁。

版本发布同样不强制标准 Action evidence。Market 只读取 GitHub Release 元数据、GitHub 提供的资产 SHA-256，以及小型 evidence，不下载插件包；有标准 evidence 时，还会从其声明的成功 workflow run 读取不可变 Actions artifact，并要求其中 evidence 与 Release evidence 完全一致。没有 evidence 时允许发布并记录为“未自动验证”；如果 Release 已附带 evidence 但 evidence 无法绑定该 run、已过期或内容无效，则拒绝发布，不会静默回退。

审核历史采用有界保留：每个快照至少保留最近 3 次证据，已批准快照证据永久保留；终态任务和其余证据分别按配置的天数清理。

审核员可以通过受权限保护的管理 API 为不可变快照提交确定性检查任务：

```text
POST /api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs
GET  /api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs
```

Market Web 只持久化任务，不运行 Git、Docker 或投稿代码。独立 worker 从同一数据库原子领取任务并查询 GitHub Actions；每个快照最多存在一个 queued/running 任务，运行任务带有可过期 lease，旧 worker 不能提交已经被接管的结果。

生产 Compose 默认持续运行专用 worker：

```bash
scripts/prod_compose.sh up
docker compose --env-file .env.production -f docker-compose.prod.yml \
  logs -f review-worker
```

审核工作区的 Worker 运维卡每 15 秒读取一次只读状态，显示稳定实例 ID、
最近心跳、当前任务、队列积压、24 小时基础设施失败率和维护积压。生产环境
应保持 `REVIEW_WORKER_ID` 在重启间稳定；横向扩容时为每个实例配置唯一值。
每次启动会生成新的 incarnation token，旧进程不能覆盖或停止替代实例；超过
30 天未出现的退役 Worker ID 会从运维视图隐藏，并在后续注册时回收。
后台不会通过该界面控制进程、执行 Docker 命令或清理数据。

宿主机直接运行 CLI 仍可用于诊断：

```bash
ENVIRONMENT=production uv run python scripts/run_review_worker.py \
  --worker-id market-review-worker-1
```

部署或诊断时也可只尝试处理一项任务：

```bash
ENVIRONMENT=production uv run python scripts/run_review_worker.py \
  --worker-id market-review-worker-manual \
  --once
```

worker 只需要网络访问 GitHub API 和已迁移的 Market 数据库。标准 workflow 未完成或 GitHub 暂时不可用时任务会有限重试；完成结果会形成对应的不可变 evidence。

## 代码签名系统

### 签名流程

1. **创建密钥对**（管理员）
   ```bash
   POST /api/v1/signatures/admin/keys
   {
       "name": "production-key",
       "set_as_default": true
   }
   ```

2. **生成签名**（插件审核通过后）
   ```bash
   POST /api/v1/signatures/plugins/{plugin_id}/sign
   ```
   系统会自动：
   - 从 GitHub 拉取 Python 文件
   - 计算每个文件的 MD5
   - 生成 EC (P-256) 签名
   - 存储签名记录

3. **客户端验证**
   ```bash
   POST /api/v1/signatures/verify
   {
       "plugin_name": "my-plugin",
       "version": "1.0.0",
       "author": "author_name",
       "repo_url": "https://github.com/xxx/neko_plugin_xxx",
       "files": [
           {"path": "main.py", "content": "..."},
           {"path": "utils.py", "content": "..."}
       ],
       "signature": "base64_encoded_signature"
   }
   ```

### 签名格式

签名载荷格式：
```
plugin_name|version|author|repo_url|files_hash
```

其中 `files_hash` 是所有 Python 文件 MD5 的组合哈希。

### 获取公钥

客户端需要公钥来验证签名：
```bash
GET /api/v1/signatures/public-keys
```

返回：
```json
{
  "name": "production-key",
  "public_key": "-----BEGIN PUBLIC KEY-----\n...",
  "is_default": true,
  "created_at": "2024-01-01T00:00:00"
}
```

## 认证说明

所有需要认证的接口需要在请求头中添加：

```
Authorization: Bearer <access_token>
```

获取令牌：
1. 调用 `/api/v1/auth/login` 或 `/api/v1/auth/register`
2. 从响应中获取 `access_token`
3. 在后续请求中使用该令牌

## 环境配置

### 必需配置

- `SECRET_KEY`: JWT 签名密钥（生产环境必须修改）
- `ORY_HYDRA_ADMIN_URL`: Market 后端使用的 Hydra introspection 资源入口。生产环境应指向受限的 `https://<auth-host>:8443`，不能使用浏览器公开的 443 入口。
- `ORY_HYDRA_PUBLIC_URL`: Hydra 的浏览器公开入口，保持标准 HTTPS 443，不得指向内部资源端口。
- `AUTH_DOMAIN_SERVICE_URL`: Auth Domain 受限资源入口，是 Market 唯一的角色和权限来源；生产环境应与 introspection 使用相同的 `:8443` 服务端入口。
- `AUTHORIZATION_TIMEOUT_SECONDS`: Auth Domain 权限查询超时秒数，默认 `3`。
- `AUTHORIZATION_INTERNAL_TOKEN`: Market 调用 Auth Domain 权限接口的服务凭据，必须与 Auth 服务器一致。
- `ACCOUNT_SUMMARY_INTERNAL_TOKEN`: Auth Web 调用 Market 账户摘要接口的凭据，必须对应 Auth 的 `market_account_summary_token`，不能与 `AUTHORIZATION_INTERNAL_TOKEN` 或其他 Auth Domain token 混用。
- `AUTH_DOMAIN_MARKET_TOKEN`: Market 查询 Auth 权威用户名、邮箱和账号状态的独立服务凭据；不得与权限查询凭据复用。
- `PERSONALIZATION_TIMEOUT_SECONDS`: Auth/Servers 个性化查询超时秒数，默认 `3`。Auth 或已启用的 Servers 来源不可用时 `/auth/me` 明确返回 503；未启用 Servers 时社区资料字段为空，均不使用 Market 的旧快照冒充最新资料。

Market 的路由继续声明诸如 `plugin:review` 的业务权限 code，不判断中央角色名称。每次认证请求都会按稳定 `auth_user_id` 从 Auth Domain 读取 `market` 应用权限；Auth Domain 不可用或返回不合法数据时，受保护接口失败关闭，不回退到 Market 数据库中的旧管理员字段。

Market 管理后台只负责本站成员列表和 `is_active` 访问开关。权限目录、角色、角色成员关系以及最后一个 Auth owner 的保护都在 Auth 管理台完成；`market_owner` 和 `system_admin` 可凭 `authorization:manage` 管理 Market 应用，但不能越权管理 Auth 或其他应用。

### 可选配置

- `COMMUNITY_SERVICE_URL`: N.E.K.O.Servers 的服务端地址，Market 通过其 Profile Directory 读取昵称、头像和介绍。Servers 尚未部署时与下方 token 同时留空，社区资料字段会返回空值。
- `PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN`: Market 调用 Profile Directory 的独立服务凭据，必须与 Servers 端配置一致；必须与 URL 同时配置或同时留空。
- `GITHUB_TOKEN`: GitHub Personal Access Token（用于私有仓库）
- `REVIEW_AUTO_ENQUEUE_ON_SUBMIT`: 首次正式提交后自动创建确定性审核任务，默认关闭。
- 带新仓库/ref/commit 的 Revision 会始终创建审核任务；仅修改元数据时复用同一 commit 的证据，不重复执行。
- `REVIEW_JOB_MAX_ATTEMPTS`: 基础设施瞬时故障的总尝试次数（包含首次执行），默认 10。
- `REVIEW_JOB_RETRY_DELAY_SECONDS`: 自动重试间隔秒数，默认 60。
- `REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS`: 当前 commit 暂无标准 Workflow run 时的短轮询总次数，默认 3；到期后转人工审核。
- `REVIEW_WORKFLOW_DISCOVERY_RETRY_DELAY_SECONDS`: 标准 Workflow run 短轮询间隔秒数，默认 20。
- `DATABASE_URL`: 数据库连接字符串（默认 SQLite）

## License

MIT
