# X-Blog 路线图

更新日期：2026-12-18 · 状态：进行中的规划（每个里程碑结束时复盘调整）

X-Blog 是自托管、双语、SSR + PWA 的个人技术博客，同时也是我们探索前沿技术、框架和
工程理念的实验场。路线图遵循两条线并行：稳定地把内容体验和运维做扎实，同时用有时间盒、
有指标、可回滚的实验持续引入新技术。

## 推进原则

- **单机运维预算**：默认只依赖现有的 Oracle ARM64 单机、PostgreSQL、Valkey、Caddy 和
  Procrastinate worker；引入新守护进程、外部服务或付费 API 必须给出明确收益和退出路径。
- **实验有假设和止损线**：每项探索先写清“要改善哪个指标 / 用户结果”，用 feature flag 或
  独立分支上线；没有可测收益就删除实验代码和文档，不留下半成品。
- **默认路径不降级**：实验开关关闭时，现有行为、缓存语义、SEO、PWA 离线、可访问性和
  `just ci` 全绿保持不变；所有对外行为变化同步更新权威文档和 OpenAPI/生成类型。
- **先做原生平台标准，再引入框架**：浏览器能力（WebAuthn、Speculation Rules、View
  Transitions 等）和已有栈能力优先；不为了“新”替换能工作的基础组件。
- **项目内不引入 Rust 源码**：不新增 `.rs` 代码、Rust crate 或需要自维护 Rust 工具链的
  组件；Rust 实现的工具只能以封装好的 CLI（如 uv、ruff）或现成 Python 包 / wheel 的
  形式使用，不进入仓库的源码构建。

## 当前基线（2026-12）

- 版本 `0.5.1`；后端 Python 3.15 + FastAPI + SQLAlchemy 2 + PostgreSQL 19 + Valkey +
  Procrastinate；前端 Nuxt 4.7 + Vue 3.5 + Vite+（pnpm）并带 PWA 离线阅读与离线书签全文搜索。
- 已落地：管理员与读者 Passkeys（WebAuthn，含免密登录与读者第二因素）、`/llms.txt`、
  逐篇/页面 Markdown 与只读 `/mcp`（含 Prometheus/Grafana 观测及两套官方客户端验证）；
  默认关闭的 Webmention 接收与审核队列；响应式图片与媒体归档；双语静态页；搜索路由/旁路
  索引；内容与翻译健康检查；审计日志；备份预览与恢复计划；实验开关约定与本地预览路径；
  较完整的单测 + Playwright e2e + 本地 CI 门槛。
- 已知不完善：MCP 仍只有只读工具且没有真实流量使用数据；实验护栏的 PR 预览依赖本地
  compose/e2e 等价路径（单机不额外部署预览环境）；依赖的小版本仍靠 Renovate 逐条更新。

## 阶段一：接下来 2–4 周 — 把新能力产品化并建立实验护栏

| 项目                                               | 交付                                                                                                                                                         | 验收/指标                                                                                                                                         | 风险与放弃条件                                                                             |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| Agent 接口观测与真实客户端验证                     | 给 `/mcp` 和 `/llms.txt` 增加轻量 Prometheus 计数（请求数、工具调用、错误、延迟）；用至少两个真实 MCP 客户端各走通一次初始化、工具发现、搜索、取文           | 指标能在 Grafana 看到；真实客户端连接成功；未知工具/非法参数仍返回 JSON-RPC 错误；无草稿泄漏                                                      | 不为兼容某个客户端破坏规范；协议版本升级只改适配层并补契约测试                             |
| 读者 Passkeys（第二阶段登录/2FA）                  | 让读者账号也能注册 passkey（先用 passkey 作为 TOTP 的替代 2FA，再评估无密码登录）；复用挑战/验证逻辑，补恢复码与邮箱找回说明                                 | 读者 passkey 注册/登录/删除/跨账号隔离测试通过；旧密码 + TOTP 流程不变；删除最后凭据不锁死账号；e2e 覆盖注册与登录                                | 若数据模型/前端流程改动过大，拆成“共享 WebAuthn 层”和“读者 UI”两小步；保留密码 + TOTP 回退 |
| 导航体验实验：Speculation Rules + View Transitions | 在文章/系列列表的站内链接上试点 prefetch/prerender，页面切换使用跨文档 View Transitions；排除 admin、搜索、登录；处理 CSP nonce 与 post-activation 计数防护  | 使用现有首屏/Web Vitals 指标对比基线；确认 prerender 不重复触发浏览量/点赞/接口写操作；不支持 API 的浏览器保持现状；`prefers-reduced-motion` 生效 | 若导航延迟/INP 无可见改善或产生计数副作用，移除该实验；不引入 SPA 化改造                   |
| 实验护栏：PR 预览与功能开关约定                    | 为探索性改动提供最小 feature flag 约定（env/配置）；补一个 PR 预览或本地等价验证路径，避免直接推 `main` 绕过规则；建立实验模板（假设、指标、回滚、清理日期） | 至少一个后续实验通过开关/预览走通；主分支保护规则与团队流程一致；临时依赖豁免有清理日期                                                           | 若 Oracle 单机资源不足，预览采用本地 compose + e2e 替代；不为流程引入额外常驻服务          |

## 阶段二：1–3 个月 — 内容与分发能力深化

| 项目                                       | 交付                                                                                                                                                  | 验收/指标                                                                                                                | 风险与放弃条件                                                                               |
| ------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------- |
| 双语混合检索                               | 在现有 CJK/trgm 搜索之上增加本地 embedding（发布/翻译时由 worker 生成）+ pgvector（开发环境 sqlite-vec）；先作为候选集混合排序，保留旧搜索兜底        | 建立黄金查询集（含中英跨语言查询）；对比 top-5 召回与 p95 延迟；worker CPU/RAM/镜像体积在 ARM64 预算内；达不到收益则删除 | embedding 模型/扩展在 ARM64 或 PG19 上不可用、或延迟/内存超预算时不推进                      |
| Nuxt 组件岛屿 / 更细粒度 partial hydration | 选一个低交互静态组件做 component island 试点，对比 shipped JS 与首屏指标；保持 SSR、SEO 和 PWA 离线不变                                               | `bundle-budget` 与 `measure:first-screen` 有可量化改善；e2e + 离线书签回归通过；只推广到真正受益的组件                   | 岛屿限制与现有客户端状态冲突或收益不明显时停留在单个试点                                     |
| Open Web 分发实验                          | 评估 Webmention 接收（评论审核队列、链接验证、限流）或 ActivityPub 只读发布；先做最小可验证、默认关闭的模块                                           | 能验证外站提及并进入审核；不会自动发布/绕过评论审核；有清晰的安全边界与限流记录                                          | 反垃圾/签名验证成本过高或维护负担超出单人可承受范围时只保留调研文档                          |
| 运行时对照：Nitro Bun / 预编译 ASGI wheel  | 前端用 Nitro 的 Bun preset 构建对照 Node 26；后端仅评估以现成 Python 包 / wheel 分发、无需在仓库引入 Rust 源码的 ASGI 运行时（如可用）与 uvicorn 对照 | 用现有 `load-test`/首屏指标比较冷启动、p95、RSS、镜像大小；Playwright、PWA 和原生依赖全部通过                            | 没有稳定可复现的优势或需要自建 Rust 工具链就保持 Node/uvicorn 默认，不把实验参数写进生产配置 |
| OpenTelemetry tracing（可选）              | 若现有 Sentry + Prometheus 仍无法定位 SSR→API→DB→worker 的跨服务延迟，试点 OTLP tracing 到现有 Grafana 栈                                             | 单次请求瀑布可追踪，采样开销和导出端资源在单机预算内；敏感信息不进 span                                                  | 资源占用明显或排障收益被 Sentry 覆盖时不引入 Tempo/Collector 等常驻组件                      |

## 阶段三：3–6 个月 — 按数据选择的探索赌注

以下候选不预先承诺，按阶段一/二的指标和兴趣选 1–2 个：

- **AI 辅助写作与翻译（人审优先）**：通过远程模型 API（不自托管模型）生成翻译草稿、摘要或内容健康建议，必须经过现有翻译健康/编辑审核流，禁止自动发布；先评估成本、隐私和编辑接受率。
- **离线体验升级**：在 PWA 已缓存书签、离线搜索、离线草稿与显式离线文章库的基础上评估进一步缓存管理，优先纯客户端方案，不引入新的同步服务。
- **容器与供应链强化**：distroless 等最小运行时在 Python 3.15 生态可行后重新评估；探索镜像来源证明/签名与更细的权限降级，保持现有 Trivy/SBOM/依赖门禁。
- **性能与边缘缓存**：在真实流量数据（缓存命中、TTFB、图片体积）出来后优化 Nitro route rules/缓存策略，而不是先上 CDN 或重构渲染层。

## 进展记录（2026-12-18）

- **阶段一**：Agent 指标与两套真实 MCP 客户端验证完成（[`agent-surface.md`](agent-surface.md)）；
 读者 Passkeys 已落地并补上可发现凭据免密登录与 WebAuthn conditional UI 自动填充（保留
 密码 + TOTP / Passkey 第二因素回退，详见 [`passkeys.md`](passkeys.md)）；导航 Speculation Rules / View Transitions 实验实测对 NuxtLink
  SPA 导航无收益，已按止损移除并记录于 [`experiments.md`](experiments.md)；实验开关约定、
  本地预览路径与 `.github/pull_request_template.md` 已补齐。
- **阶段二**：运行时对照、组件岛屿试点、Webmention 模块与双语混合检索可行性评估均已
  给出实测结论，详见 [`experiments.md`](experiments.md)、
  [`webmentions.md`](webmentions.md) 与
  [`bilingual-search-evaluation.md`](bilingual-search-evaluation.md)。双语检索因 worker
  RSS 与镜像成本暂不实现；OpenTelemetry tracing 已评估，现有 Sentry + Prometheus
  足以覆盖当前单机场景，不引入 Tempo/Collector（记录见 [`experiments.md`](experiments.md)）；
  已补上轻量 `X-Request-ID` 边缘→代理→后端贯穿与慢代理/后端日志；
  Webmention 已补齐 `/admin/webmentions` 审核页、文章页已批准提及展示与默认关闭的显式发送端
`/admin/webmention-outbox`（SSRF 安全发现端点、记录失败/手动重试），以及按文章批量重发
Update 通知（仅限当前已成功目标、需显式确认），均保持前后端默认关闭；
  便携 JSON 备份/恢复也已覆盖 Webmention 审核与 outbox 记录（按文章 slug 与 URL 自然键）。
  Webmention 接收端补齐重复提交的 Update/Delete 语义：重新验证来源并更新标题、来源消失或
  不再链接时移出公开列表并保留管理队列记录，瞬时失败保持上次状态。
- **阶段三**：离线体验升级的纯客户端切片已落地——缓存书签的离线全文搜索索引与匹配
  片段（复用 `xblog-bookmarks-v1` 缓存）、文章编辑器离线草稿（自动保存失败时写入本机、
  重新打开可恢复/丢弃、保存成功后清理），以及显式离线文章保存与管理页 `/offline`
  （独立 `xblog-offline-posts-v1` 缓存、MessageChannel 确认、访客可用、无服务端/同步
  改动，详见 [`offline.md`](offline.md)）、未缓存离线导航的静态回退页 `/offline.html`
  与离线存储占用/缓存项统计、`/offline` 临时运行时缓存的独立计数与一键清理（保留显式离线
  文章、书签副本与静态回退缓存），并补上默认不自动 `skipWaiting` 的 Service Worker 更新提示
  （等待中的新 worker 由页内横幅显式触发 `skip-waiting` 后单次刷新，后台可见性检查节流
  30 分钟，详见 [`offline.md`](offline.md)）；供应链强化为发布镜像启用 BuildKit provenance +
  SPDX SBOM attestation，仍以 digest 部署。AI 辅助翻译以默认关闭的远程模型 API
  草稿端点落地（支持 OpenAI Chat Completions、OpenAI Responses API、
  Anthropic Messages API；显式确认、仅生成未发布草稿、API key 后端隔离、审计记录），
  并补上复用同一 provider 配置、默认关闭的 AI 摘要建议（只返回编辑器建议，需管理员点击
  应用并保存，不直接改库）与 AI 审阅建议（按高/中/低优先级返回最多 8 条编辑建议，只展示
  不改稿），详见 [`translations.md`](translations.md)。内容分发补上 JSON Feed 1.1 端点
  `/rss/feed.json`（支持分类/标签/语言范围、摘要/全文模式、ETag/304 与 Nuxt 代理，并输出
  全局与语言范围的 feed 自动发现链接）；页脚补上仅在捕获到 `beforeinstallprompt` 时显示的
  安装应用入口；`/offline` 增加离线文章标题/slug 客户端筛选与匹配计数；只读 MCP 增加 `list_posts` 分页浏览工具
  及静态页 `list_pages`/`get_page` 工具（配 `/pages/{slug}.md`、`/api/pages/{slug}/markdown` 条件请求端点与
  `/llms.txt` Pages 索引）；`/llms.txt` 资源列表加入 JSON Feed 并补上讨论流 JSON Feed `/rss/comments.json`（与 RSS/Atom
  讨论订阅一致，保持审核/可见性/语言与条件请求契约）；AI 端点新增可选共享 UTC 自然日请求上限
  `AI_DAILY_REQUEST_LIMIT`（Valkey 跨 worker 计数 + 本地回退，0 为不限）。新增默认关闭的
  无钱包发布版本签名 manifest 实验（服务器 Ed25519 密钥、公开字段/正文哈希、版本 hash chain、
  公开 keyring 与独立离线验证脚本，详见 [`publication-manifests.md`](publication-manifests.md)）。
  另加完全本地自管理的签名发布账本（全局 append-only hash chain、公开查询端点、离线 `--ledger`
  校验、删除后历史保留与备份恢复，以及 `/admin/ledger` 管理页、空账本历史回填、服务端链校验
  状态、自包含离线验签包与离线检查点防回滚校验、编辑器内最新签名状态/内容漂移字段/历史版本提示、
  管理页签名覆盖统计与管理账本分页、 公开文章页最新签名版本区（默认关闭开关控制）和只读 MCP
  `get_post_manifest` 工具，不联网、不上公链、不引入额外密钥/依赖）。
  静态页面 CMS 补齐 Markdown 导出/导入（`kind: "page"` frontmatter 校验、
  预览与仅草稿导入）、逐页版本历史（创建/导入/更新快照、与当前版本
  diff 对比、可撤销恢复、slug 重定向与翻译组语言校验）以及草稿页只读
  预览链接（目的隔离 JWT、列表/撤销、发布/改名/改语言/凭据变化失效，
  详见 [`pages.md`](pages.md)）。只读 MCP 补齐 `list_categories`/`list_tags`
  分类标签发现工具，并为 `list_posts` 增加按分类、标签、系列过滤能力；
  补充 `list_authors` 作者发现工具、文章元数据作者对象与 `list_posts` 作者过滤，
  并修正公开作者索引计数以排除未来的定时文章。Webmention outbox 增加按文章批量重试
  失败目标端点与管理页确认表单（仅重试 `status=failed` 目标，审计 metadata 标记
  `retry_failed`）。公开 `/api/search` 与搜索页补齐 `series`（系列 slug）筛选，
  可与关键词、分类、标签、日期、排序、语言及分页组合并进入缓存键；搜索接口与
  搜索页继续补齐 `author_id` 作者筛选（URL 可分享、非法值忽略、进入缓存键）。
 内容健康检查补齐过期页面草稿（与文章草稿同一 30 天阈值与上限截断，面板新增统计、
 列表与页面管理入口）。审计日志列表/导出与 `/admin/audit` 增加按目标摘要关键词
 筛选（大小写不敏感、转义 `%`/`_` 通配符，并回显在导出 `filters.target`）。只读 MCP
 增加 `list_archive` 月份归档桶工具（语言过滤，草稿与未来定时文章不计入）。
 数据导出新增超级管理员专用的 `/api/export/newsletter.csv`（确认状态与日期筛选、
 流式输出、公式注入中和且不导出确认 token），管理首页导出卡增加订阅者 CSV 入口。

## 明确暂不做

- 微服务、Kubernetes、Kafka/NATS、额外向量数据库或 Elasticsearch：单机博客的现有 PostgreSQL + Valkey + Procrastinate 足够，新增常驻组件不划算。
- 把整站从 Nuxt 重写到 Astro/SPA 或全面采用 Vue Vapor：除非阶段一的渲染实验证明有数量级收益，否则只做局部组件对照。
- Yjs/Automerge 多人协同编辑：当前是单作者内容流，没有协作需求；如未来出现多编辑者再评估。
- 自托管 LLM 聊天机器人：先把内容做成 agent-readable 并拿到真实需求，再看是否需要对话能力。
- 自动发布、自动审核评论或静默降级安全检查：探索功能不得绕过现有质量与安全门槛。
