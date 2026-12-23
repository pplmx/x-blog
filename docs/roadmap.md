# X-Blog 路线图

更新日期：2026-12-23 · 状态：进行中的规划（每个里程碑结束时复盘调整）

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

## 读者体验路线（候选池）

博客的主要受众是读者，而不是开发者或管理员。以下方向围绕首次到访、阅读过程、发现订阅、
互动留存和双语无障碍展开，复用现有的 PWA 离线、收藏/高亮、关注、评论订阅、双语内容、
去重 feed 与后台能力；不预先承诺进入哪个阶段，按读者行为和小步验证的成本收益挑选。
所有候选默认遵守：**未登录可完整阅读、通知可关闭、隐私默认私有、不做黑箱推荐、不因功能
增加新的常驻服务**。

### 首批建议验证

| 方向                      | 最小切片                                                                       | 验收/指标                                                                 | 风险与放弃条件                                                                  |
| ------------------------- | ------------------------------------------------------------------------------ | ------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| 继续阅读与系列进度        | 记录单篇阅读位置，首页/书签区展示“继续阅读”；系列页显示已读进度与下一篇        | 登录读者跨设备可恢复，访客本地可用；系列导航和离线回归通过                | 同步若需要新服务或高频写入，先只做本地 + PWA；不做阅读行为打分                  |
| 读者开始页 / 主题阅读路径 | 增加“从这里开始”和可配置的主题阅读路径；文章结尾给同系列/同主题下一篇推荐      | 路径页可被文章、系列和首页到达；首屏/SEO/PWA 回归通过；观察继续阅读转化   | 不维护第二套内容库，路径只是现有文章/系列的展示编排；无收益的路径入口可删       |
| 文章更新日志与内容保鲜    | 公开展示最后更新时间、非敏感 diff 摘要和“已更新”提示；过期内容链接到新版本     | 只暴露公开版本；feed 的 updated/RSS/JSON 契约正确；开关关闭时现有输出不变 | 不公开草稿或编辑历史中的敏感元数据；diff 语义无法稳定生成时只展示时间与人工说明 |
| 关注流与“自上次访问以来”  | 登录读者首页聚合关注的作者/标签/分类/系列/读者更新和未读标记；提供通知偏好入口 | 无关注时回退现有首页；语言过滤、空态/失败态有测试；未登录行为不变         | 不做黑箱排序或高频推送；聚合成本超出单机预算时只保留按主题订阅                  |
| 公开阅读列表与可分享高亮  | 在现有收藏夹/高亮上增加默认私密的公开开关、只读分享页和引用链接                | 未公开内容不可探测；取消公开立即失效；分享页无需登录且 SEO 可控           | 先不开放全文批注社区；需要额外审核/反滥用成本时只保留个人链接                   |
| 评论引用回复与线程入口    | 支持引用正文或评论回复，提供“我参与的讨论”和线程订阅管理                       | 引用锚点安全渲染、审核规则不变、订阅可退订；讨论页与通知中心回归通过      | 不改变现有评论审核门槛；复杂富文本引用不进入本切片                              |

### 后续候选

- **发现与订阅**：更细粒度的作者/系列/标签/语言/评论线程订阅入口；把已保存的搜索条件做成 RSS/JSON/邮件订阅；
  Newsletter 公开归档；WebSub 实时推送；上传音频 + transcript 与 Podcast RSS 已实现（见进展记录），
  后续仅评估服务端 TTS 生成及 worker CPU 与存储预算。
- **互动与留存**：评论引用/精选/作者回复标记、讨论串订阅；读者公开书单；私密阅读统计、连续阅读和
  年度回顾（默认私有、可导出/删除）；周/月阅读摘要与通知偏好中心。
- **阅读体验与无障碍**：字号/行高/行宽/护眼/高对比/减少动画/专注模式；悬浮目录、章节锚点与脚注
  预览；屏幕阅读器语义与自动化 axe 回归；TTS/音频播放降级；单篇打印与系列 EPUB/Markdown 导出。
- **双语与多语言**：中英对照/并排阅读、术语表和译注悬停；明确展示当前语言、译文完整度和 AI 辅助
  标记；翻译不完整时给出清晰回退。
- **信任与传播**：参考来源与引用链接区、更新历史和读者可理解的发布记录/校验入口；引用卡片、复制为
  Markdown、分享图和公开书单；保持本站 canonical 与讨论入口回流。
- **读者反馈闭环**：匿名聚合的“有帮助”反馈、零结果搜索词、退出页和内容衰减报告，用于决定内容与
  阅读体验优先级；不引入第三方追踪，不做侵入式问卷。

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

## 进展记录（2026-12-22）

- **读者体验路线**：新增 `/start` 开始页（置顶精选、系列路径、分类/标签主题与最新文章，
  保留语言过滤，支持空态/失败重试/部分失败提示，并从首页 Hero 与全局页脚进入，加入 sitemap）。
- **文章更新日志（默认关闭实验）**：新增 `GET /api/posts/{slug}/updates` 与文章页更新记录区，
  只基于公开可见的修订快照汇总字段名与正文行数差，隔离草稿及定时前置编辑；开关关闭时
  现有公开输出不变，feed 更新时间契约补充测试覆盖。
- **关注流与“自上次访问以来”**：关注流支持 `language` 过滤，首页与 `/follows` 保留语言筛选；
  新增读者 `follows_seen_at` 游标与 `POST /api/reader/me/follows-feed/seen`，返回并标记上次
  访问以来的新文章与关注读者已审核评论；关注区提供通知偏好入口。无关注与未登录行为保持
  回退/不变。
- **公开阅读列表与可分享高亮**：高亮新增默认私密的 `is_public` 开关（迁移 + 所有者 PATCH），
  公开后提供匿名只读分享页 `/highlights/{id}` 与 `GET /api/highlights/{id}`，仅输出摘录原文、
  来源文章与读者公开身份，不返回私密备注；取消公开/隐藏原文/删除后立即 404，缺失页 SSR 404 且
  `noindex`。公开阅读列表沿用账号 opt-in 并补充分享链接/复制按钮与 `?view=saved` canonical SEO。
- **评论引用回复与线程入口**：评论新增有界纯文本 `quote` 字段（迁移），回复自动引用父评论、
  正文选中可引用；引用只做转义文本渲染并提供安全的 `#comment-{parent_id}` 锚点，审核/通知/回复
  规则不变。`/comments` 增加“我参与的讨论”标签与 `GET /api/reader/me/discussions`（公开帖子、
  我的评论数、公开评论数、最近活动与订阅状态），并链接到账户页 `#followed-discussions` 线程订阅
  管理入口；备份与读者数据导出同步保留引用字段。
- **阅读舒适度偏好**：在既有字号 A−/A+ 基础上增加行高 3 档、版心标准/宽屏、减少动效与专注模式
  （隐藏目录/相关文章/评论区并居中正文），偏好保存到 localStorage 并由 client boot plugin 在所有
  页面恢复；`--reader-leading` 接入 Markdown 行高，`html[data-reader-motion="reduce"]` 复用系统
  reduced-motion 的动画折叠语义。纯客户端切片，不改后端/OpenAPI，SSR 默认输出与既有排版不变。
- **系列 Markdown / EPUB 导出**：新增 `GET /api/series/{slug}/markdown` 与 `/epub`（按系列顺序、
  仅公开可见文章、支持 `language` 过滤、旧 slug 重定向、ETag/304 与附件下载）；EPUB 3 使用确定性
  ZIP 元数据、`mimetype` 首项存储、共享 sanitized Markdown→XHTML 渲染器（图片保留绝对站点链接，
  不拉取外链）与严格 XML 可解析章节；系列页提供带当前语言筛选的导出入口，Nuxt 中间件代理
  `/series/{slug}.md` 与 `.epub` 二进制下载。单篇打印/PDF 路由保持既有行为。
- **双语对照阅读**：新增公开 `GET /api/posts/{slug}/translation`，仅返回同一翻译组内公开可见的
  对应语言文章内容（草稿/定时稿 404）；文章页在存在已发布译文时提供“双语对照”开关，支持
  `?bilingual=1` SSR/可分享状态、宽屏双栏窄屏堆叠、译文单独打开链接，以及加载/失败回退不阻塞
  当前语言正文；当前语言正文仍承担主 canonical SEO 与摘录高亮。
- **双语透明度与回退提示（breaking API 字段扩展）**：`posts` 新增 `ai_assisted` 字段（迁移、
  备份/克隆/AI 翻译草稿生成路径同步，人工审核发布后才公开）；公开 `PostDetail`、
  译文链接和并排译文对象暴露 `ai_assisted`，文章页始终展示当前语言与 AI 辅助徽标（含双语
  两栏），管理端文章/翻译列表展示同一标记；分组文章缺少已发布语言时公开
  `missing_translation_languages`，页面明确提示缺失语言并说明当前展示的回退版本。
- **术语表与译注悬停**：新增 Markdown 内联语法 `{{术语|译注}}`，渲染为可聚焦的
  `.glossary-term`（`tabindex="0"`、`role="note"`、转义后的 data 属性），代码块/行内代码与
  不完整标记保持原样；MarkdownContent 复用现有悬停/聚焦浮层机制，在鼠标悬停、键盘聚焦或
  触屏点击时展示术语与译注，移出/失焦/Escape/滚动/缩放/内容切换隐藏，纯前端切面。
- **读者反馈闭环（breaking API 调整）**：文章页新增匿名“有帮助/没帮助”反馈，后端仅保存每篇
  聚合计数并通过 `POST /api/posts/{slug}/feedback` 原子累加、在 `PostDetail` 返回计数；搜索日志
  增加零结果计数，`GET /api/admin/stats/searches` 直接改为 `{ top_terms, zero_result_terms }`
  结构（不保留旧列表兼容层）；新增 `GET /api/admin/stats/feedback` 汇总有用率与低评分文章，
  管理仪表盘展示零结果搜索词、读者反馈汇总与需关注文章。
- **内容衰减报告**：新增 `GET /api/admin/stats/views/decay`（`days/stale_days/min_previous_views/limit`），
  基于 `post_views_daily` 对比最近与前一个窗口列出阅读量下滑的公开文章，并列出超过 `stale_days`
  未更新的公开文章（含累计阅读与未更新天数）；管理仪表盘新增可重试的“内容衰减报告”卡片。
- **参考引用与复制 Markdown**：文章页自动提取正文中的唯一外部 HTTP(S) 链接，忽略相对/站内/
  `mailto`/代码块/图片，按出现顺序渲染“参考与引用”区（显示域名并通过 `rel="noopener noreferrer nofollow"` 新标签打开）；分享栏在正文存在时提供“复制为 Markdown”，输出带标题的
  `# title` + 原文 Markdown，复用剪贴板降级与无障碍状态播报；纯前端切片，不改后端/OpenAPI。
- **文章朗读（TTS 降级）**：文章头部新增浏览器 `speechSynthesis` 朗读控制，将 Markdown 转为可朗读
  纯文本（跳过代码块与原始 HTML）并按句切分为有界 utterance；支持播放/暂停/继续/停止、按文章
  语言映射 BCP-47 语音、错误提示与重试，不支持的浏览器隐藏入口；卸载或切换文章时取消播放，纯前端
  切片，不改后端/OpenAPI。
- **脚注悬浮预览**：MarkdownContent 对脚注引用做事件委托，鼠标悬停或键盘聚焦时在视口内展示
  对应脚注纯文本预览（剔除返回箭头、不引入第二个 `v-html` 注入面）；移出、失焦、Escape、滚动、
  窗口缩放或内容切换自动关闭，点击跳转脚注与返回链接保持既有行为；不改 Markdown/API 契约。
- **年度阅读回顾（私密）**：新增 `GET /api/reader/me/year-review`（按读者本地日历与时区聚合、
  仅统计公开可见文章），返回年度已读篇数/阅读分钟/活跃天/最长连续、12 个月分布、常读分类/
  标签/语言及当年摘录/收藏/评论数；新增 `/year-review` 页面（年份切换、月度柱状图、分类标签
  语言、足迹卡片、空态/失败重试/未登录提示），并从 `/history` 提供入口；不改数据库结构。
- **引用卡片与分享图**：文章末尾新增“引用本文”卡片，支持 APA / MLA / BibTeX 切换（方向键/Home/
  End 键盘操作）、复制引用与剪贴板降级/状态播报；分享栏在文章存在封面时直接打开封面，否则
  链接到现有 `/api/cover` 动态封面生成端点作为“分享图”入口；抽取共享剪贴板工具，后端/API
  无改动。
- **评论精选**：`comments` 新增 `is_featured` 字段（迁移、`CommentPublic`/管理队列暴露），
  管理端可对已审核评论“设为精选/取消精选”（未审核返回 409，驳回或读者/访客编辑自动清除精选）；
  公开评论列表精选优先排序并展示“精选”徽标（顶层与回复均支持）；备份快照/恢复同步该字段，
  不改变评论审核门槛与通知语义。
- **搜索条件订阅源**：新增 `/rss/search.xml` 与 `/rss/search.json`，复用搜索 API 的
  `q/category/tag/series/author_id/language/sort/date_from/date_to` 查询参数与校验规则，输出
  最多 20 条的 RSS 2.0 / JSON Feed 1.1（支持 `full`、条件 GET/feed 缓存及镜像全部筛选的
  `rel=self` URL）；搜索页在文章模式且查询合法时提供当前筛选条件的 RSS/JSON 订阅链接。
- **周刊公开归档**：新增公开 `GET /api/newsletter/archive`（`page/limit/language`），按
  `WEEKLY_DIGEST_TIMEZONE`（默认 Asia/Shanghai）的周一到周日分组公开可见文章，只含文章摘要
  信息、不含任何订阅者或投递数据，空周省略并使用统一分页信封；新增 `/newsletter/archive`
  页面（周报列表、语言筛选、空态/失败重试、分页、站内入口链接），不新增数据库表。
- **周刊内容语言偏好**：`newsletter_subscribers` 与 `reader_notification_prefs` 新增可空
  `digest_language`（迁移），发送周报时按收件人语言过滤公开文章（无匹配则跳过不发送/不盖章）；
  访客订阅表单/确认页支持选择摘要语言并由 token 更新（`POST /api/newsletter/digest-language`），
  读者通知偏好页支持设置/清除 `PUT /api/reader/me/notification-preferences/digest-language`，
  confirm 响应与读者数据导出同步字段。

## 进展记录（2026-12-23）

- **读者公开书单**：收藏夹新增默认私密的 `is_public` 开关（迁移），读者可把命名收藏夹发布为只读公开书单；
  新增匿名 `GET /api/reading-lists/{id}`（仅公开可见文章、分页与作者公开身份，私密/缺失统一 404）
  与 `GET /api/readers/{id}/lists` 公开索引；`/bookmarks` 文件夹管理增加公开/私密切换、打开与复制链接，
  读者主页展示公开书单入口，新增 `/lists/{id}` SSR 分享页（分页、空态、失败重试、复制链接、404 noindex 与 SEO）。
- **阅读配色偏好**：文章阅读设置新增默认/护眼/高对比三档配色并本地持久化；通过覆盖 Tailwind 中性色令牌
  在浅色与深色模式下统一重映射页面表面、边框与文本层级，护眼采用暖纸色阶、高对比强化明暗对比，
  默认档保持现有外观；纯客户端切片，不改后端/OpenAPI。
- **公开书单订阅源**：新增匿名 `/rss/lists/{id}/feed.xml` 与 `/feed.json`（仅公开可见文章、
  `full` 全文/摘要模式、ETag/304 与 feeds 缓存、读者私密字段与邮箱不外泄，私密/缺失统一 404）；
  Nuxt 边缘代理保留条件请求头，公开书单分享页提供 RSS/JSON 入口，文件夹改名/公开切换即时失效缓存。
- **保存的搜索与新文章提醒**：登录读者可在搜索页保存当前关键词/分类/标签/系列/作者/语言/排序/日期
  条件（`GET/POST/PATCH/DELETE /api/reader/me/saved-searches`，每读者上限 50，名称唯一），
  搜索页展示已保存搜索并支持恢复、删除与开关新文章提醒；开启提醒的保存搜索接入现有 `new_post`
  通知通道（站内信、Web Push 与可选邮件 `email_new_post`，遵守 `new_post` 退出与账号停用），
  按标题/摘要/正文关键词、分类、标签、系列、作者、语言与日期范围匹配新发布文章；读者数据导出与账号删除同步覆盖。
- **无障碍回归补强**：管理端布局新增跳到正文链接与可聚焦 `main` 地标；axe e2e 覆盖“从这里开始”、
  周刊归档、关于页、公开书单分享页以及护眼/高对比阅读配色（明暗主题），并修复引用标签、代码复制、
  引用选中、首页/开始页 CTA、公开书单订阅入口、深色页脚与高对比配色的文本对比度问题。
- **通知中心筛选与清理**：`GET /api/reader/me/notifications` 新增 `kind` 类型筛选（与 `unread` 组合），
  通知页支持“只看未读”、按通知类型筛选、筛选空态与清除筛选；新增 `DELETE /api/reader/me/notifications/read`
  仅删除当前读者已读通知（二次确认、失败重试），不影响未读与未读数，并补足 API/页面回归测试。
- **分类/系列/作者 JSON Feed 补齐**：新增 `/rss/category/{name}.json`、`/rss/series/{slug}.json` 与
  `/rss/authors/{id}.json`，与现有 XML Feed 共享语言/全文参数、缓存失效、ETag/304 与 404/422 边界；
  分类、标签、系列、作者页补发 `application/feed+json` 自动发现链接，底层抽取共享 scoped feed 渲染辅助函数。
- **通知中心无障碍**：新增登录读者通知中心 axe e2e（明暗主题），修复通知类型、标为已读、清除已读与偏好加载提示的浅色层级对比度。
- **月度阅读回顾**：新增私密 `GET /api/reader/me/month-review`（按读者本地月份聚合已读文章、阅读分钟、活跃天数/最长连续、常读分类标签语言、摘录收藏评论数，并返回上月总量与可选月份列表）；新增 `/month-review` 页支持月份切换、上月对比、空态/失败重试与私有提示，从阅读历史入口到达，并复用年度回顾的时段聚合辅助函数。
- **月度阅读回顾邮件**：新增默认关闭的 `email_monthly_recap` 偏好（迁移、通知偏好页开关、数据导出同步）与 Procrastinate 每月 1 日任务（`MONTHLY_READING_RECAP_CRON`）；按 `WEEKLY_DIGEST_TIMEZONE` 汇总上月阅读回顾并发送中英文 HTML/文本邮件，含月度回顾链接、上月对比、`monthly_recap_sent_at` 幂等、SMTP 缺失/部分投递重试语义与完整测试。
- **回顾页资源优化与无障碍**：年度/月度回顾 locale 从公共入口改为 `/year-review`、`/month-review` 路由懒加载，减少公共首屏字典体积；新增月度回顾 axe 回归（明暗主题），并复测通知偏好新增开关后的通知中心无障碍。
- **WebSub 实时推送（默认关闭）**：配置 `WEBSUB_HUB_URL` 后 worker 每分钟向 hub 发布新可见文章（`websub_notified_at` 幂等标记、计划文章到点后触发、hub 失败保留重试、PG advisory lock 隔离）；主 RSS 响应附带 hub/self `Link` 自动发现头，未配置时完全保持原行为。
- **移动端视口回归扩展**：`mobile-no-horizontal-overflow` e2e 覆盖扩展到标签、作者、开始页、周刊归档、关于页、访客书签与搜索页，320/390px 均无横向溢出。
- **文章级评论订阅源**：新增 `GET /rss/posts/{slug}/comments.{xml,json}` 与 `comments.atom.xml`，仅输出该公开文章下已审核评论（草稿/计划文章统一 404，旧 slug 301 到新地址），共享评论可见性门槛、条件请求与 feeds 缓存失效；文章页评论标题栏增加 RSS 入口，页头自动发现 RSS/Atom/JSON Feed，Nitro 代理同步支持新路径与媒体类型。
- **文章音频与 Podcast RSS**：文章可上传 MP3/M4A/OGG/WAV（`/api/upload/audio`，管理员鉴权、50MB 上限、MIME/扩展名/魔数校验，文件存于 `/static/audio/...`），支持可选文字稿与时长；文章页展示 HTML5 音频播放器、可展开文字稿和 Podcast RSS 入口；新增 `/rss/podcast.xml`（仅已发布有音频文章，含 enclosure 类型/大小、`itunes:duration`/author/explicit、ETag/304 与 feeds 缓存失效）及前端代理；备份/恢复、版本历史/恢复与克隆同步音频字段。
- **保存搜索订阅与 Podcast 自动发现**：已保存搜索 chip 直接提供 RSS/JSON Feed 链接（与当前搜索页共用查询串构建工具，保留全部筛选条件），全站 `<head>` 增加 Podcast RSS 自动发现链接。
- **公开播客索引页**：新增公开 `GET /api/podcast`（分页、`has_transcript`/时长/分类元数据、posts 缓存命名空间与 ETag/304），新增 `/podcast` 页展示可播放节目列表、订阅入口、空态/失败重试与分页；页脚与 `sitemap.xml` 增加播客入口，文章音频组件复用共享时长格式化工具。
- **主订阅源音频附件**：主 RSS/JSON/Atom Feed 在有音频的文章条目中同步输出 `enclosure`、JSON Feed `attachments`（含大小、MIME 与时长）和 Atom `link rel=enclosure`，普通文章输出保持不变。
- **Podcast JSON Feed**：新增 `/rss/podcast.json`（仅音频文章、JSON Feed attachments、ETag/304 与 feeds 缓存）、Nuxt 代理、播客页与全站 head 自动发现，补齐播客订阅格式一致性。
- **保存搜索 OPML 导出**：已保存搜索栏新增 OPML 2.0 下载按钮，把全部已保存搜索的绝对 RSS 地址导出为可导入阅读器的订阅文件（XML 转义与筛选查询串共用现有 Feed URL 构建逻辑）。
- **播客页浏览器回归**：`/podcast` 纳入 320/390px 移动端无横向溢出、公共页 axe 明暗主题扫描，并新增带音频节目的 Playwright 播放器/文字稿/订阅入口测试与音频文章明暗主题 axe 回归。
- **音频文章 SEO 元数据**：音频文章页面输出 `og:audio`/`og:audio:type` 与 `BlogPosting.audio`（`AudioObject`，含内容 URL、MIME 与 ISO 8601 时长），普通文章输出保持不变。
- **音频文字稿搜索**：关键词同时匹配文章标题/摘要/正文与 `audio_transcript`，CJK bigram sidecar 同步收录并以替换语义维护；PostgreSQL 为文字稿新增独立 tsvector GIN 索引（迁移）与分段 OR 查询，搜索摘要可定位并安全高亮文字稿命中。
- **播客语言筛选**：`GET /api/podcast` 与 Podcast RSS/JSON Feed 支持按 `zh`/`en` 内容语言筛选（缓存键、self URL 与 feed 语言标签同步；未筛选的混合语言 feed 不声明单一 language 标签，与主 feed 契约一致），播客页增加语言筛选器、空态提示与按当前语言收窄的订阅链接；全站 head 自动发现按 UI 语言收窄的 Podcast feeds，`llms.txt` 与 MCP `get_site_info` 同步暴露 Podcast RSS/JSON Feed；文章内音频组件的订阅链接按文章内容语言收窄，页脚 RSS 订阅入口按 UI 语言收窄。
- **作者归档语言筛选**：`GET /api/authors/{id}/posts` 支持 `language` 查询过滤（非法语言 422），作者归档页接入共享语言筛选器并同步 canonical、空态提示、分页与作者 RSS/JSON Feed 的 `lang` 链接，补齐 `useSeo` 的 locale/分页 prev-next 元数据与页内 `aria-live` 分页公告；作者 RSS 语言过滤补充回归测试。
- **周刊归档语言与 SEO 同步**：周刊归档页的 canonical、prev/next 分页链接、页码 clamp 与空态提示均保留当前内容语言筛选，避免筛选页被合并到无 `lang` 的 canonical。

## 明确暂不做

- 微服务、Kubernetes、Kafka/NATS、额外向量数据库或 Elasticsearch：单机博客的现有 PostgreSQL + Valkey + Procrastinate 足够，新增常驻组件不划算。
- 把整站从 Nuxt 重写到 Astro/SPA 或全面采用 Vue Vapor：除非阶段一的渲染实验证明有数量级收益，否则只做局部组件对照。
- Yjs/Automerge 多人协同编辑：当前是单作者内容流，没有协作需求；如未来出现多编辑者再评估。
- 自托管 LLM 聊天机器人：先把内容做成 agent-readable 并拿到真实需求，再看是否需要对话能力。
- 自动发布、自动审核评论或静默降级安全检查：探索功能不得绕过现有质量与安全门槛。
