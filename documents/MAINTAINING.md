# 代码维护指南

说明性注释与文档字符串统一使用中文，保留代码标识符和工具指令的原样。注释重点解释设计原因、业务约束和容易误用的边界，不逐行复述代码。

本机工作区用于阅读和修改代码。测试与构建由 GitHub Actions 执行，项目部署并运行在 Steam Deck 上。开发、验证和部署约定见 [项目指令](../AGENTS.md)。数据库不因代码修改而重建或清空。

## 1. 调用关系

```mermaid
flowchart TD
    HTTP[controllers/http.py：HTTP 与会话] --> Facade[services/facade.py：事务与操作入口]
    MCP[controllers/mcp.py：MCP 适配] --> Facade
    Registry[services/actions.py：操作元数据] --> MCP
    Registry --> Facade
    Facade --> Access[services/access.py：归属与权限]
    Facade --> Domains[services/：各领域操作]
    Domains --> DB[(PostgreSQL / 开发 SQLite)]
    Facade --> Submit[services/submission：提交版本与 Job]
    Submit --> Stores[repositories：入队、领取与索引写入]
    Worker[worker.py：轮询与续租] --> Stores
    Worker --> Handler[services/processing/document_index.py：索引任务处理]
    Handler --> Stores
    Handler --> Formats[services/processing/formats：解析与分块]
    Stores --> DB
```

HTTP 和 MCP 仅承担传输适配，不复制业务逻辑。直接字节上传／下载有独立事务入口，但仍调用同一套权限策略。

## 2. 后端文件职责

| 文件 | 职责 |
| --- | --- |
| `rag_center/app.py` | 组装应用、控制器与生命周期，保留现有启动入口 |
| `rag_center/controllers/http.py`、`rag_center/controllers/mcp.py` | Web 和 MCP 的请求、响应、路由及认证适配 |
| `rag_center/services/actions.py` | 操作分组、权限、写入标记、MCP 说明与请求模型注册 |
| `rag_center/services/schemas.py` | Web 和 MCP 共用的请求模型 |
| `rag_center/services/facade.py` | 参数校验、事务入口、写入锁、幂等回执、鉴权顺序与审计 |
| `rag_center/services/access.py` | 实时密钥状态、知识库归属、文件归属与访问范围 |
| `rag_center/services/knowledge_bases.py` | 知识库增删改查 |
| `rag_center/services/files/documents.py` | 文档查询、正文读取、删除与任务状态查询 |
| `rag_center/services/submission/documents.py` | 文档创建、版本提交、手动重试与入队 |
| `rag_center/repositories/db.py`、`rag_center/repositories/models.py` | 数据库连接、会话工厂与 ORM 表定义 |
| `rag_center/repositories/document_submissions.py` | 在业务事务内写入文档、版本与待处理任务 |
| `rag_center/repositories/job_claims.py` | 数据库中的任务领取、续租和阶段更新 |
| `rag_center/repositories/document_indexes.py` | 查询可复用向量、原子写入索引与发布状态 |
| `rag_center/services/files/transfers.py` | 上传会话、字节接收、原文件下载与每次请求重新鉴权 |
| `rag_center/services/search.py` | 授权范围内召回、混合排名、来源返回与上下文展开 |
| `rag_center/services/retrieval.py` | 分词、向量请求与相似度计算 |
| `rag_center/services/accounts.py` | 网页密钥管理、资源用量、操作记录 |
| `rag_center/services/resources.py` | 显式共享依赖，不保存用户请求状态 |
| `rag_center/services/quota.py` | 用户存储预留、文件数限制 |
| `rag_center/services/files/storage.py` | 本地文件类型与内容校验 |
| `rag_center/services/serializers.py` | 知识库、文件的公共响应结构 |
| `rag_center/services/processing/document_index.py` | 解析、分块、向量生成、发布事务和自动重试 |
| `rag_center/services/processing/maintenance.py` | 周期性清理过期认证记录和文件资源 |
| `rag_center/services/processing/formats/registry.py` | 按扩展名选择解析和分块方法 |
| `rag_center/services/processing/formats/` | TXT、Markdown、PDF、图片、DOCX、PPTX 和 XLSX 的解析模块和共用分块规则 |
| `rag_center/services/files/office_package.py` | 上传与 Worker 共用的 Office 容器类型和解压体积校验 |
| `rag_center/services/files/media.py` | 图片格式、像素、帧数和解码量校验 |
| `rag_center/services/files/ocr.py` | 本地 OCR 模型缓存、帧抽样及文字去重 |
| `rag_center/worker.py` | 轮询、领取任务和续租，调用索引 Handler 并调度定期清理 |
| `rag_center/services/authentication.py` | 账号密码登录、自主注册、网页登录会话、API 密钥认证 |

### 新增一个业务操作

1. 在 `services/schemas.py` 定义请求模型，保留 `extra="forbid"` 和必要的长度、数量限制。
2. 在对应领域类中实现操作，接收已有 `Session`、`Principal`、当前密钥和请求模型。
3. 在 `services/actions.py` 注册模型、分组、权限与是否写入。需要向 MCP 暴露时填写说明。
4. HTTP 和 MCP 共用 `Service.run`，在同一事务中提交业务修改、入队记录、审计和幂等回执。索引 Handler 管理消费阶段的事务，Repository 使用调用方提供的会话。
5. 为权限边界和实际业务结果增加测试。HTTP/MCP 的工具定义无需再维护独立列表。

## 3. 必须保留的约束

- `Principal` 只代表身份，不能当成长期有效的权限快照。每次调用都读取当前密钥状态。
- 处理幂等回执前仍需检查凭证、操作权限及当前资源可见性；重复删除只返回不含原文的回执。
- 完整 API 密钥只在创建时返回，不能进入回执缓存、日志或长期前端状态。
- `rate_limit` 会立即提交计数，必须在业务变更之前调用，不能插入业务事务中间。
- 写入与 worker 发布按“用户 → 文件 → 任务”的顺序持锁。解析和供应商网络请求不放在发布事务里。
- `latest_version` 是最近提交的版本；`current_version` 是已成功发布的版本。只有 worker 发布阶段可推进后者。
- 发布必须重新检查任务 claim、删除状态及最新版本，并保证向量数量与文本块数量一致。
- 图片 OCR 没有文字时发布 `stored` 版本，保留原图与当前版本指针，但 `indexed_at` 为空且不调用向量服务。不要将此状态混同于 `ready` 或伪造索引成功。
- 原图预览复用短期下载凭证，每次访问都执行下载授权检查；只允许受支持的栅格图片 inline，禁止直接内嵌任意上传文件。
- 修改解析／分块规则时同步更新 `CHUNK_PROFILE`，避免错误复用历史向量。
- Office 片段用 `source_location` 保留 Word 章节或表格行、PPT 幻灯片编号、Excel 工作表和单元格范围。PDF 页码和图片帧号沿用 `page`。
- XLSX 以只读模式逐行处理可见工作表。`formats/excel.py` 限制工作表数、行号、列数和扫描量，之后仍应用共用文本与片段数量上限。
- 文件系统和 SQL 不属于同一个事务。写入失败可能留下未引用文件；后续接对象存储时需设计补偿清理，不可在回滚时随意删除可能仍被引用的上传源文件。
- 不记录供应商／SQLAlchemy 的原始异常文本，它们可能包含文件正文或凭证。记录任务 ID、异常类型和安全的用户提示即可。

## 4. 前端组织

| 路径 | 职责 |
| --- | --- |
| `src/App.vue` | 根布局、导航与唯一 workspace 的创建和提供 |
| `src/components/*View.vue` | 登录、知识库、搜索、密钥、操作记录等展示和交互 |
| `src/components/WorkspaceDialogs.vue` | 管理弹窗与表单展示 |
| `src/composables/useWorkspace.ts` | 工作空间状态、异步操作编排、轮询和组件生命周期 |
| `src/api.ts` | HTTP 传输、CSRF、响应解析、错误类型和文件传输 |
| `src/workspaceApi.ts` | 具名业务接口、请求与响应类型、幂等策略 |
| `src/composables/asyncActions.ts` | 界面异步操作的统一忙碌状态、防重复触发与错误展示 |
| `src/context.ts` | 类型明确的依赖注入入口；子视图不另建 workspace |
| `src/types.ts` | HTTP 响应和表单类型，不使用 `any` 传递业务数据 |
| `src/labels.ts` | 与状态无关的界面文案 |
| `src/style.css` | 统一样式与响应式规则 |

`useWorkspace` 的业务方法直接调用 `workspaceApi`。交给组件的方法统一通过 `bindAsyncActions` 管理错误和忙碌状态。内部编排调用原方法，让失败中断后续步骤。初始化、后台轮询和批量上传各自管理生命周期和失败恢复。

修改响应结构时同步更新后端 serializer 和前端类型。表单使用副本；关闭弹窗清空正文与完整密钥。异步文件列表响应需检查请求序号、知识库、页码和账户，避免过时请求覆盖当前视图。批量上传绑定开始时选定的知识库。

前端已启用严格类型检查及未使用变量检查；格式统一由 Prettier 维护。不要将业务分支重新塞回多条语句的模板事件表达式中。

## 5. 数据库与回归检查

已有迁移是冻结的 schema 快照，不导入当前应用模型。以后修改表结构时新增迁移，不重写 `0001_initial.py`。测试每次使用独立 schema，并显式指定查询和迁移版本表的 schema；即使初始化失败，清理回调也会执行。

`0002_development_login.py` 增加可选用户名并允许手机号为空，保留已有手机号用户及其资源归属。测试密码只从服务端配置读取，不能下发到健康检查响应或页面，也不能在生产环境开放测试登录入口。SQLite 批量迁移重建用户表时，由迁移入口统一切换并恢复当前连接的外键设置。

`0003_index_completion_time.py` 为文档版本增加可空的 `indexed_at`。只能在 worker 发布事务中记录实际完成时间，历史记录不使用创建时间回填。前端 `documentIndex.ts` 统一处理阶段、汇总、完成提醒与轮询间隔；`DocumentIndexStatus.vue` 负责展示，不推测未记录的百分比进度。

`0004_image_provided_text.py` 增加可空 `provided_text`：`None` 表示原有自动解析，非空表示 Agent 提供的图片正文。领取任务时随 claim 携带，重试与模型重建必须保留；缓存内容哈希同时纳入图片及提供的文字，禁止相同图片的不同正文共享错误向量。版本 `size` 包含原图与配套 UTF-8 文字；删除清理时同时清除正文。`read_document.source` 与元数据 `text_source` 使用 `provided`、`ocr`、`text` 区分来源。

```powershell
.venv\Scripts\ruff.exe check rag_center tests scripts migrations
.venv\Scripts\ruff.exe format --check rag_center tests scripts migrations
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m pytest --postgresql -q

Set-Location frontend
npm.cmd run check
npm.cmd test
npm.cmd run format:check
npm.cmd run build
Set-Location ..

# 运行开发服务后，在实际 Edge 中验证流程；仅创建和删除专用验收资料
.venv\Scripts\python.exe scripts/ui_smoke.py
```

常驻 worker 和开发启动器共用 `Worker.run`。临时数据库／文件系统故障记录安全错误后继续运行；任务内部故障只影响当前任务。
