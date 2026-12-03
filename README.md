# AI 复核草稿队列（内部接口 · 幂等入队 · 生效事件外发）

会员空间平台「模型网关与 AI 复核队列」模块的内部服务：业务模块把 AI 生成的草稿交给本服务入队，本服务负责结构化输出校验、`gw_request_id` 幂等、级别状态机判定，并在草稿生效 / 驳回 / 过期时用 outbox 表 `ai_draft_events` 记录事件，由投递任务至少一次地推给订阅模块。

本服务只提供内容，不提供任何对外发送通道：没有邮件、短信、IM、Webhook 出站接口，出站只发生在投递任务对订阅方 webhook 的事件推送。

## 1. 技术栈与版本

| 组件 | 版本 |
| --- | --- |
| Python | 3.11.9（要求 3.11+） |
| FastAPI | 0.115.6 |
| SQLAlchemy | 2.0.36（2.x 声明式 `Mapped` / `mapped_column`） |
| Alembic | 1.14.0 |
| PostgreSQL | 16.16 |
| psycopg | 3.2.3 |
| jsonschema | 4.26.0（Draft 2020-12 校验器） |
| pytest | 8.4.2 |

没有引入任何向境外发送数据的第三方 SDK；依赖全部在 `requirements.txt`。

## 2. 目录结构

```
app/
  main.py                     ASGI 入口（/healthz + 路由注册）
  config.py                   环境变量读取，无默认口令
  db.py                       Engine / Session 工厂（按 URL 懒加载）
  models.py                   drafts、ai_draft_events 两张表的 ORM 定义
  schemas.py                  请求 / 响应 Pydantic 契约
  auth.py                     服务凭证校验（X-Service-Token，常量时间比较）
  api/review_drafts.py        四个内部端点
  services/schema_registry.py ai_content 结构化输出 schema 注册表与校验器
  services/levels.py          级别状态机（requested_level → final_level → status）
  services/outbox.py          outbox 写入（只 flush，不 commit）
  services/drafts.py          入队、审批、驳回、过期（事务边界由调用方持有）
  workers/outbox_dispatcher.py 至少一次投递任务（FOR UPDATE SKIP LOCKED + 指数退避）
  subscribers/reference_receiver.py 订阅方参考实现（按 draft_id 去重）
alembic/versions/0001_create_drafts_and_ai_draft_events.py  唯一一条迁移
tests/                        62 条用例，跑真实 PostgreSQL 16
scripts/                      离线自检、取证脚本（schema 快照、证据页、截图）
docs/checks/                  命令原始输出与 ac-states.log
docs/evidence/                截图与证据页
```

## 3. 依赖安装与数据库启动

两条安装命令都要跑：先装运行依赖，再装开发 / 测试依赖。

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt         # 运行依赖（FastAPI / SQLAlchemy / Alembic / psycopg / jsonschema）
pip install -r requirements-dev.txt     # 开发与测试依赖（pytest / ruff / mypy / httpx）
```

数据库不在本仓库内，仓库只提供 `docker-compose.yml` 与启动命令，不依赖任何外部托管服务。镜像 `pgvector/pgvector:pg16` 基于 PostgreSQL 16，附带 pgvector（本模块只用核心能力，扩展预装以便同库共存）。

```bash
cp .env.example .env            # 填入 POSTGRES_PASSWORD 与 REVIEW_SERVICE_TOKEN
docker compose up -d db
docker compose exec db pg_isready -U postgres -d ai_review   # 期望 accepting connections，退出码 0
export DATABASE_URL="postgresql+psycopg://postgres:<db-password>@<db-host>:15433/ai_review"
alembic upgrade head            # 期望 0001 (head)
```

容器内的库名是 `ai_review`，宿主端口由 `.env` 的 `PG_PORT` 决定（默认 15433）。`db` 服务带 `pg_isready` 健康检查，`docker compose ps` 的 STATUS 出现 `healthy` 即就绪；也可用 `docker compose exec db pg_isready -U <user> -d <database>` 的退出码判断（0 就绪）。

## 4. 环境变量（对接点）

所有配置与密钥只从环境变量读取，代码与仓库内没有任何真实口令，也没有任何默认凭证。`DATABASE_URL` 与 `REVIEW_SERVICE_TOKEN` 缺失时，进程在启动阶段直接抛 `ConfigurationError` 退出（见 `app/config.py` 的 `require_database_url` / `require_service_token` 与 `app/main.py` 的 lifespan），不会带着空串或字面量跑起来。

| 变量 | 必填 | 用途 |
| --- | --- | --- |
| `DATABASE_URL` | 是 | PostgreSQL 16 连接串，形如 `postgresql+psycopg://<user>:<password>@<db-host>:<port>/<database>`，服务、Alembic 与 pytest 共用；缺失时启动即失败 |
| `REVIEW_SERVICE_TOKEN` | 是 | 内部调用方共享的服务凭证；请求头 `X-Service-Token` 必须与它逐字相同。缺失时服务启动即失败（不回退任何默认值）；运行期被摘掉时业务端点返回 503 |
| `OUTBOX_SUBSCRIBER_URL` | 投递任务必填 | 订阅方 webhook 地址，接收 `ai_draft_events` 事件 |
| `OUTBOX_BATCH_SIZE` | 否（默认 50） | 单轮最多领取事件条数 |
| `OUTBOX_MAX_ATTEMPTS` | 否（默认 8） | 单条事件最大投递次数，超过后不再领取 |
| `OUTBOX_BACKOFF_SECONDS` | 否（默认 5） | 指数退避基数，第 n 次失败等待 `基数 × 2^(n-1)` 秒 |

`.env.example` 只有变量名与示例形态，复制成 `.env` 后填真实值；`.env` 已在 `.gitignore` 中。

与其他工单的对接点：模型网关只调用 `POST /api/review/drafts`（携带服务凭证与 `gw_request_id`）；订阅模块只接收投递任务推送的事件体（见第 8 节），不直接读本服务的库。

## 5. 数据库迁移

```bash
alembic upgrade head
alembic current            # 期望输出 0001 (head)
alembic check              # 期望 No new upgrade operations detected.
```

迁移 `0001` 建两张表：

- `drafts`：业务表，含 `id`(UUID) / `org_id` / `site_id` / `created_at` / `created_by` / `updated_at` / `deleted_at`，以及 `feature_code`、`source_type`、`source_id`、`title`、`ai_content`(JSONB)、`schema_id`、`schema_version`、`gw_request_id`、`drafter_id`、`requested_level`、`final_level`、`status`、`level_reason`、`effective_at`、`rejected_at`、`expired_at`、`rejection_reason`。
- `ai_draft_events`：outbox 表，含 `id`(UUID) / `org_id` / `site_id` / `created_at` / `created_by` / `updated_at` / `deleted_at`，以及 `event_type`、`draft_id`(外键 → `drafts.id`)、`feature_code`、`source_type`、`source_id`、`payload`(JSONB)、`published_at`、`attempt_count`、`last_error`、`available_at`。

幂等靠数据库唯一约束 `uq_drafts_gw_request_id`（`drafts.gw_request_id` 唯一索引）实现，不依赖进程内缓存：插入语句是 `INSERT ... ON CONFLICT (gw_request_id) DO NOTHING RETURNING id`，重复提交时 PostgreSQL 在唯一索引上直接判冲突、返回 0 行，服务在同一事务内回读已有草稿并返回同一个 `draft_id`。整条链路只有一个外层事务，没有 SAVEPOINT，因此后续步骤失败会把这次插入一起回滚，重试同一 `gw_request_id` 时表里本来就是空的。

部分索引 `ix_ai_draft_events_pending`（`available_at`，条件 `published_at IS NULL`）供投递任务领取未发布事件。

## 6. 启动

```bash
uvicorn app.main:app --host <bind-address> --port 8080
```

启动前先导出 `DATABASE_URL` 与 `REVIEW_SERVICE_TOKEN`：lifespan 会调用 `validate_runtime_config()`，任一缺失立即抛 `ConfigurationError` 并让进程退出（退出码非 0），不会以空凭证对外提供接口。

接口文档随服务在 `/docs`、`/openapi.json`（FastAPI 自带，仅内网使用）。

## 7. 接口

所有 `/api/review/**` 端点要求请求头 `X-Service-Token`；缺失或错误返回 401（`{"detail":{"code":"invalid_service_token"}}`），服务端未配置凭证返回 503（`service_token_not_configured`）。

### 7.1 POST /api/review/drafts

入队一条 AI 草稿。可选请求头 `X-Org-Id`、`X-Site-Id`（UUID，写入业务表的 `org_id` / `site_id`；非法 UUID 返回 400 `invalid_uuid_header`）。

请求体字段：`feature_code`、`source_type`、`source_id`、`title`、`ai_content`(对象)、`schema_id`、`schema_version`(整数)、`gw_request_id`、`drafter_id`、`requested_level`(`L1`/`L2`/`L3`)。多余字段返回 422（Pydantic `extra=forbid`）。

响应字段：`draft_id`、`status`、`final_level`、`requested_level`、`level_reason`、`feature_code`、`source_type`、`source_id`、`schema_id`、`schema_version`、`gw_request_id`、`drafter_id`、`idempotent_replay`、`event_ids`、`created_at`、`effective_at`。

| 情形 | 状态码 | 说明 |
| --- | --- | --- |
| 首次入队且判定为生效 | 201 | `status="effective"`，`event_ids` 含一条 `ai.draft.effective` |
| 首次入队但待审 | 201 | `status="pending_review"`，`event_ids` 为空 |
| 同一 `gw_request_id` 再次提交 | 200 | `idempotent_replay=true`，`draft_id` 与首次相同，不新增草稿、不新增事件 |
| `ai_content` 不符合 `schema_id`+`schema_version` | 422 | `detail.code` 为 `schema_validation_failed`、`schema_not_found` 或 `schema_version_not_found`，`detail.errors` 给出逐条路径与原因；不落库 |

### 7.2 GET /api/review/drafts/{id}/effective-content

| 情形 | 状态码 | 响应 |
| --- | --- | --- |
| 草稿为 `effective` | 200 | `draft_id`、`status`、`final_level`、`schema_id`、`schema_version`、`feature_code`、`source_type`、`source_id`、`title`、`content`（即 `ai_content`）、`effective_at` |
| 草稿为 `pending_review` / `rejected` / `expired` | 409 | `{"detail":{"code":"draft_not_effective","status":"<当前状态>"}}` |
| 不存在或已软删除 | 404 | `draft_not_found` |

### 7.3 POST /api/review/drafts/{id}/decision

复核动作，请求体 `action`(`approve`/`reject`)、`reviewer_id`、`reason`(可选)。仅 `pending_review` 可流转：状态变更与 outbox 行在同一事务写入；非待审返回 409 `draft_state_conflict`，不存在返回 404。

### 7.4 POST /api/review/drafts/{id}/expire

过期动作，请求体 `reason`(可选)。仅 `pending_review` 可流转，写 `ai.draft.expired`。

## 8. 订阅方对接说明（outbox 投递）

事件在草稿状态变更的同一事务内写入 `ai_draft_events`；投递任务 `python -m app.workers.outbox_dispatcher --once`（或 `--loop`）领取 `published_at IS NULL`、`attempt_count < OUTBOX_MAX_ATTEMPTS`、`available_at <= now()` 的行，`SELECT ... FOR UPDATE SKIP LOCKED` 保证多进程不重复领取。

投递语义是**至少一次**：HTTP 调用成功但提交前崩溃会重投，订阅方必须幂等。

推送体即 `payload` 列，字段：

| 字段 | 说明 |
| --- | --- |
| `event_id` | 事件 UUID，与 `ai_draft_events.id` 相同 |
| `event_type` | `ai.draft.effective` / `ai.draft.rejected` / `ai.draft.expired` |
| `draft_id` | 草稿 UUID，**订阅方去重键** |
| `feature_code`、`source_type`、`source_id` | 草稿归属 |
| `schema_id`、`schema_version` | 内容结构版本 |
| `final_level`、`status` | 生效级别与状态 |
| `title` | 草稿标题 |
| `occurred_at` | 状态变更时刻（ISO 8601，UTC） |
| `reason` | 仅驳回 / 过期且提供原因时出现 |

请求头：`X-Event-Source: ai-review-draft-queue`、`X-Event-Id`、`X-Event-Type`。

重试：非 2xx 或超时记一次失败，`attempt_count` 加一，`last_error` 记录原因，`available_at` 推后 `OUTBOX_BACKOFF_SECONDS × 2^(n-1)` 秒；达到 `OUTBOX_MAX_ATTEMPTS` 后停止领取，保留行供人工排查。

去重：一条草稿只产生一条终态事件（生效 / 驳回 / 过期），因此以 `draft_id` 为键即可。参考实现见 `app/subscribers/reference_receiver.py`（`claim` 成功才应用，失败时释放），生产环境把 claim 做成订阅侧表的唯一索引即可。

## 9. 测试

先跑离线自检：不碰数据库、容器或网络，只断言与数据库无关的契约（幂等 SQL 编译产物、`ai_content` schema 闸门、级别判定、outbox payload、迁移版本可解析）。

```bash
python scripts/offline_selfcheck.py
# 末行 RESULT: offline self-check passed，退出码 0
```

下面的用例只跑真实 PostgreSQL 16，没有 SQLite 回退：AC1 的端到端幂等与 AC3 的事务回滚依赖唯一索引和真实事务，离线自检不替代这部分；连不上库就直接退出（退出码 2），不会静默跳过。

```bash
export TEST_DATABASE_URL='postgresql+psycopg://<user>:<password>@<db-host>:15433/ai_review'
export REVIEW_SERVICE_TOKEN='<service-token>'
python -m pytest -v
```

`TEST_DATABASE_URL` 与 `REVIEW_SERVICE_TOKEN` 必须显式给出（没有默认值），`conftest.py` 在会话开始时执行 `alembic upgrade head`（顺带验证迁移），每个用例结束后 `TRUNCATE drafts, ai_draft_events`。

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_ac1_idempotency.py` | 同 `gw_request_id` 两次 → 1 条草稿、`draft_id` 相同；唯一索引在库层拒绝重复行；6 线程并发提交仍只有 1 条 |
| `tests/test_ac2_schema_validation.py` | 7 种不合规 `ai_content` + 未知 schema / 版本 → 422 且两表 0 条；v2 需要 `sources`；422 不占用 `gw_request_id` |
| `tests/test_ac3_transaction.py` | outbox 写入后抛异常 → 两表均 0 条（直接调用服务层与经过 HTTP 各一条）；生效草稿与事件同事务提交；待审草稿不写事件 |
| `tests/test_ac4_effective_content.py` | `pending_review` / `rejected` / `expired` → 409；生效 → 200 且内容逐字相等；未知 id → 404；无凭证 → 401 |
| `tests/test_state_machine.py` | 级别状态机 7 组参数化用例 + 缺置信度 + 级别不降级 |
| `tests/test_outbox_dispatch.py` | 只投一次、失败退避后重投、按 `draft_id` 去重、应用失败释放 claim、非 2xx 视为投递失败、请求头与请求体 |
| `tests/test_auth.py` | 无凭证 401、错凭证 401、运行期缺 token 503、健康检查免鉴权、非法 `X-Org-Id` 400 |
| `tests/test_config_gate.py` | `require_service_token` 对空值 / 纯空白抛 `ConfigurationError`；缺 token 或缺 `DATABASE_URL` 时启动即失败；`app/` 下无任何默认 token 字面量 |
| `tests/test_compose_contract.py` | `docker-compose.yml` 用 `pgvector/pgvector:pg16`、带 `pg_isready` 健康检查、端口 15433、口令只从环境变量取、挂载扩展初始化脚本 |

## 10. 证据

- `docs/checks/`：`offline-selfcheck.log`、`deps-install.log`、`alembic-upgrade.log`、`alembic-current.log`、`alembic-check.log`、`pytest.log`、`mypy.log`、`ruff.log`、`build.log`、`schema.log`、`ac-states.log`（AC / 状态项 / 期望 / 实测 / 证据文件 五列）。
- `docs/evidence/`：`report.html`（由真实日志生成的证据页）与截图。
- 重新生成：`python scripts/schema_snapshot.py`、`python scripts/build_evidence_page.py`、`python scripts/capture_evidence.py --base-url <服务地址> --outdir docs/evidence`。

## 11. 已知限制

1. 投递任务以单批事务发送并标记；长事务期间会持有行锁，高吞吐场景建议改为「先标记投递中、再异步确认」的两阶段写法。
2. `feature_code` 未登记时使用默认策略 `DEFAULT_POLICY`（`L1`、自动生效上限 `L1`、置信度下限 0.60）；真实接入时应把每个业务方登记进 `FEATURE_POLICIES`。
3. schema 注册表在代码内维护，新增 schema 需发版；未做运行时注册接口（需求未要求）。
4. outbox 投递只实现 HTTP webhook 一种通道；事件表保留 `deleted_at`，归档清理任务不在本单范围。
5. 幂等键是全局唯一（不是按 `feature_code` 分域）；同一 `gw_request_id` 换了内容再次提交仍返回首次草稿，调用方应保证请求号唯一。
6. `docker-compose.yml` 只面向本机 / 内网开发与验收；生产部署应把同一份 PostgreSQL 16 交给平台自有的数据库服务，并把 `DATABASE_URL` 指向它。本机验收使用的 PostgreSQL 16.16 实例即通过 `DATABASE_URL` 接入，与 compose 定义等价。
