# 实验与功能开关约定

X-Blog 的前沿探索默认通过可回滚的功能开关推进；没有开关、没有指标、没有退出路径的改动不进入
`main`。本文件是实验流程与开关约定的权威来源。

## 开关约定

- 前端实验/功能开关在 `nuxt.config.ts` 的 `runtimeConfig.public` 显式声明默认值
  （空 / off），在消费点用 `utils/experiments.ts` 的 `experimentEnabled()` 读取；
  不保留按实验命名的永久 key 映射。
- 真值只接受 `1`、`true`、`on`、`yes`（忽略大小写 / 空白；Nitro 会把运行时环境里的
  `1` 解析为数字 1，`experimentEnabled` 一并处理），其余一律关闭；默认必须关闭，
  不得因部署环境未设置而悄悄开启。
- 后端实验开关沿用 `Settings` 中默认 `False` / 空字符串的环境变量，代码隔离在独立服务或
  路由中，由现有权限、限流、审计中间件包裹。
- 开关只有两个状态：随实验一起提交 / 部署，或在结论出来后与实验代码、文档、测试一起删除；
  不保留“以后可能有用”的永久 dead flag。
- 实验依赖的临时豁免（如 `minimumReleaseAgeExclude`）必须写清清理条件 / 日期；实验结束
  一并清理。

## 实验记录模板

```markdown
### Experiment: <name>

- 假设（要改善的用户结果/指标）：
- 主要指标与基线：
- 护栏指标（零回归/安全/SEO/PWA）：
- 开关：`NUXT_PUBLIC_<FLAG>` 或后端 `Settings` 布尔项（默认 off）
- 验证路径：本地 production build/preview + 定向 Playwright + `just ci`（必要时 PR 预览）
- 指标观察窗口：
- 回滚步骤：关闭开关即恢复默认路径；不可回滚的副作用不得依赖开关
- 放弃条件：
- 清理日期：
```

## 实验记录：导航体验（Speculation Rules + View Transitions，已移除）

- **假设**：在内容页链接上按需预渲染、用跨文档 View Transitions 过渡页面，可以缩短读者
  感知的导航延迟 / INP，而不增加无效请求或写操作。

- **实测结果（2026-12-18）**：生产 `node-server` 构建 + 临时 SQLite 后端，用 Playwright
  新上下文从首页 hover 并点击 `/posts/prose-only-demo`，开关 off/on 各 2 轮、每轮 3 个
  样本：

  | 指标                               | 开关 off              | 开关 on                  |
  | ---------------------------------- | --------------------- | ------------------------ |
  | `<script type="speculationrules">` | 不输出                | 输出                     |
  | hover 后目标页请求                 | 0                     | 1 次（资源类型 `other`） |
  | 正常点击后 `activationStart`       | 0                     | 0                        |
  | 点击到目标 `h1` 可见（ms）         | 117/131/104；78/76/76 | 113/100/140；79/80/83    |
  | hover 后 / 点击后 view 请求        | 0 / 1（全部样本）     | 0 / 1（全部样本）        |

- **原因**：站内链接使用 `NuxtLink`，点击由 Vue Router 做客户端 SPA 导航，不会触发
  Speculation Rules 的跨文档预渲染激活，也不会触发 `@view-transition`；`activationStart`
  始终为 0，且没有新的 navigation timing 条目。开关开启时 hover 反而发出一次不会被消费的
  页面预渲染请求（只有原始 `<a>` 链接可能跨文档受益，主流程无收益）。view/history 防护
  逻辑验证不会重复计数，但没有可测的导航改善，因此按止损线移除。

- **清理（2026-12-18）**：删除 `utils/navigationExperiment.ts`、`utils/pageActivation.ts`、
  `composables/useExperiments.ts`、`public/experiments/view-transitions.css` 及对应测试；
  移除 `NUXT_PUBLIC_EXPERIMENTS_NAVIGATION` 配置/文档/部署变量；文章页恢复直接记录 view /
  history。默认行为与 SPA 导航不变，不引入 SPA 化改造。

## 实验记录：Nitro Bun preset vs Node（2026-12-18）

- **环境**：x86_64 Linux 开发机（不是生产 Oracle ARM64），Node `26.15.1`，Bun `1.4.5`，
  Nuxt 4.7.1 / Nitro 2.14.0，`NITRO_PRESET=bun pnpm exec nuxt build` 对比默认
  `node-server`；两者共用同一个临时 SQLite 后端和种子数据。

- **方法**：每轮交替启动冷进程并测 `/about` 首字节就绪时间，预热后以
  `scripts/load_test.py --duration 6 --concurrency 20 --path /about --path
  /posts/welcome-to-x-blog` 压测，取 3 轮中位数，同时读取 `/proc/<pid>/status` 的
  `VmRSS`。产物大小：Node 38,543,716 B，Bun 38,148,092 B。

- **结果（3 轮中位数）**：

  | 指标            | Node                     | Bun                      |
  | --------------- | ------------------------ | ------------------------ |
  | 冷启动到可响应  | 284.6 ms                 | 273.3 ms                 |
  | 空闲 RSS        | 123,000 KB               | 101,208 KB               |
  | 压测后 RSS      | 357,084 KB               | 183,564 KB               |
  | 吞吐            | 93.2 rps                 | 107.2 rps                |
  | p50 / p95 / p99 | 217.1 / 268.3 / 606.3 ms | 192.1 / 247.1 / 272.6 ms |
  | 错误            | 0                        | 0                        |

- **兼容性**：Bun 产物上跑通 Playwright `home-hydration`、`agent-surface`、`offline-reading`、
  `passkeys` 五个用例（含 PWA 离线和 Passkey 虚拟 authenticator）。

- **结论/决策**：Bun 在本机 x86_64 上显示可观收益（延迟与内存更低、吞吐约 +15%），但还缺
  生产 Oracle ARM64 同条件复测、容器镜像供应链评估与完整 e2e 矩阵，因此**保持 Node 为默认
  运行时**；`NITRO_PRESET=bun` 可继续作为实验开关进行复测，不为实验切换 Docker 基础镜像。

- **Granian**：`uv run --with granian` 拉取镜像超时，未确认 Python 3.15 + ARM64 预编译
  wheel 可用，按约定不引入自建 Rust 工具链，保持 uvicorn 默认。

## 实验记录：Nuxt component island 试点（2026-12-18）

- **试点**：将文章页“相关文章”列表抽为 `components/islands/PostRelated.vue`（服务端渲染、
  无客户端脚本，链接用原生 `<a>`），开启 `experimental.componentIslands` 并用
  `<NuxtIsland name="PostRelated">` 渲染；SSR HTML 正常内联（带 `data-island-uid`），
  `slug.spec.ts` 90 项单测通过。

- **测量**：生产 node-server 构建，临时后端种子库，Playwright 新上下文打开
  `/posts/welcome-to-x-blog`，统计 `/_nuxt/*.js` 的 `encodedBodySize` 与 LCP，3 次取中位数：

  | 指标       | 试点前                | 试点后                |
  | ---------- | --------------------- | --------------------- |
  | JS 文件数  | 46                    | 46                    |
  | JS 总字节  | 329,722 B             | 333,822 B             |
  | LCP 中位数 | 232 ms（420/232/200） | 220 ms（232/208/220） |

- **结论/决策**：该组件被移除的客户端代码不足以抵消岛屿运行时本身的客户端开销，文章页
  shipped JS 反而增加 4,100 B（+1.2%）；LCP 差异在噪声内。试点代码与开关已回退，不再扩大
  岛屿改造；若未来要再评估，需先找到能抵消运行时开销的大体积静态区块（或按路由隔离岛屿
  运行时），并以同一测量脚本复测。

## 评估记录：OpenTelemetry tracing（2026-12-18，暂不引入）

- **现有覆盖**：
    - 后端设置 `SENTRY_DSN` 时启用 Sentry（FastAPI + SQLAlchemy 集成，10% 采样，关闭
      PII/请求体/查询参数采集）；用于后端请求与 DB 的异常和采样瀑布。
    - Prometheus 暴露 `xblog_http_requests_total`、`xblog_http_request_duration_seconds`、
      L2 缓存、搜索路由、Agent 表面、Web Vitals、队列/worker 心跳等指标，已有
      `infra/prometheus/xblog-alerts.yml` 与 `infra/grafana/xblog-dashboard.json`。
    - 轻量请求关联（2026-12-19）：Nuxt 边缘中间件（`server/middleware/request-id.ts`）
      为每个请求校验/生成 `X-Request-ID`（8–64 位安全字符）并写入响应头/事件上下文；
      `/api/[...path]` 代理透传该 ID 到后端，后端复用合法入站 ID；Nuxt 代理与后端对
      >1s 请求都输出带 `request_id`、方法、脱敏路径、状态与耗时的结构化慢日志，代理
      502 日志同样带 ID，preview token 在路径日志中脱敏。
- **缺口**：Nuxt SSR / 浏览器 / Procrastinate worker 未接入分布式 trace；没有跨
  SSR→API→DB→worker 的 `traceparent` 传播；SSR 页面请求内部的多个 API 子请求仍是各自
  独立的边缘请求，未共享页面 ID；Caddy 配置未启用访问日志；worker 未初始化 Sentry。
- **不引入的理由**：当前是单机博客且没有“Sentry + Prometheus 无法定位跨服务延迟”的
  实际事件；要获得可视化瀑布需新增 OTLP Collector 和 trace 存储（Tempo/Jaeger）常驻服务
  及存储/维护成本，超出单机默认预算。现有指标足以定位慢路由、队列积压、worker 心跳、
  Web Vitals 与后端采样异常。
- **重新评估条件**：连续出现慢请求/worker 延迟无法用现有指标与慢日志定位，或引入新的
  多服务链路后单机预算允许；届时优先给现有 `X-Request-ID` 增加 `traceparent` 传播，再
  决定是否增加 Tempo；所有 span 必须保持不采集查询文本、用户 PII 与凭据。

## 实验记录：发布版本签名 Manifest（无钱包 Ed25519）

- **假设（要改善的用户结果/指标）**：在不引入钱包、区块链或外部服务的前提下，让公开文章
  版本可离线验证“某个公开内容快照由本站密钥签名且未被改动”。**主要指标与基线**：管理员显式
  签发成功并可被独立脚本验证；相同内容同密钥重复签发不产生新版本；内容变更/密钥轮换形成
  可验证 hash chain；签发自计时目标为毫秒级（在本地验证）。**护栏指标（零回归/安全/SEO/PWA）**：
  开关关闭时所有 manifest 路由 404、文章编辑/发布/缓存/feed/SEO 路径行为不变；manifest 载荷
  不含正文/评论/读者数据/私钥；OpenAPI/生成类型与类型检查通过；`just ci` 与定向测试通过。
- **开关**：后端 `PUBLICATION_MANIFEST_ENABLED=false` + `PUBLICATION_MANIFEST_PRIVATE_KEY`
  （base64url Ed25519 原始私钥，仅服务端）；前端 `NUXT_PUBLIC_PUBLICATION_MANIFEST_ENABLED`
  默认关闭。
- **验证路径**：`backend/nova/tests/content/test_publication_manifest.py` 覆盖禁用/认证/可见性/
  幂等/更新链/密钥轮换/删除清理/离线验证脚本；前端 `posts-id.spec.ts` 与 `api/admin/posts.spec.ts`
  覆盖编辑器面板与 API，`slug.spec.ts` 与 `manifests.spec.ts` 覆盖公开文章页签名版本区与客户端；
  生产构建 + 本地 preview 走签发→公开读取→离线脚本验证；`just ci`。
- **指标观察窗口**：2027-01-19 至 2027-03-19；记录是否有真实外部验证者、签发/验证次数与
  运维密钥成本。**回滚步骤**：关闭前后端开关即恢复原有路径；路由、UI、迁移与测试可随实验
  一起删除（manifests 表通过迁移降级/删除，不影响其它表）。**放弃条件**：无真实外部验证
  需求、密钥轮换/保管成本高于收益，或验证流程无法被独立使用。**清理日期**：2027-03-31。
  详细契约见 [`publication-manifests.md`](publication-manifests.md)。

## 实验记录：本地自管理发布账本（2026-12-19）

- **假设（要改善的用户结果/指标）**：在不接入公链、钱包、第三方日历或任何外部网络服务的前提下，
  为已签发 manifest 建立本站自己管理的全局 append-only hash chain 账本，使发布顺序与历史在
  文章/Manifest 删除后仍可离线核验。**主要指标与基线**：每次新 manifest 与账本条目同事务写入，
  幂等重发不追加；`GET /api/publication-manifests/ledger` 返回连续 sequence 与可验证签名链；
  离线脚本 `--ledger` 可校验整条链及 manifest inclusion；删除 post 后账本保留、keyring 仍包含
  历史公钥；已有 Manifest 可经 `/admin/ledger` 页面或 backfill 端点回填到空账本。**护栏指标（零回归/安全/SEO/PWA）**：manifest 开关关闭时 ledger 路由 404；账本只
  存公开 slug/version/SHA-256 与签名，不含正文/用户数据/私钥；无任何外网调用或新依赖；
  备份/恢复覆盖账本，OpenAPI/类型检查、迁移检查、定向测试与 `just ci` 通过。
- **开关**：复用 `PUBLICATION_MANIFEST_ENABLED=false` 与
  `PUBLICATION_MANIFEST_PRIVATE_KEY`，无额外开关或密钥。
- **验证路径**：`backend/nova/tests/content/test_publication_manifest.py` 覆盖空账本/签发追加/幂等不追加/
  版本链/密钥轮换 keyring/公开端点/离线 `--ledger` 校验/删除保留/空账本回填与冲突；
  `tests/ops/test_backup.py` 覆盖账本快照导出、清空恢复与篡改拒绝；前端
  `ledger.spec.ts`/`layout.spec.ts`/`publicationLedger.spec.ts` 覆盖管理页、回填与链校验状态；
  编辑器面板展示当前内容与最新 manifest 的一致性/内容漂移字段/密钥轮换/历史版本状态；
  只读 MCP 暴露 `get_post_manifest` 工具供 agent 读取最新或指定版本签名信封；
  管理账本页展示已发布文章的签名覆盖统计与待处理文章列表；
  离线 `--bundle` 自包含验签包与 `--checkpoint` 防回滚校验由脚本测试覆盖；
  `just migrate-check`、定向测试与 `just ci`。
- **指标观察窗口**：2027-01-19 至 2027-03-19；记录账本长度、离线校验次数与是否需要按站点
  清单导出。**回滚步骤**：关闭 manifest 开关即隐藏全部入口；路由、模型、迁移与测试可随实验
  一起删除（`publication_ledger_entries` 表通过迁移删除，不影响其它表）。**放弃条件**：
  不需要跨版本全局历史或离线核验，或同事务写入带来的并发 409 成本高于收益。**清理日期**：
  2027-03-31。详细契约见 [`publication-manifests.md`](publication-manifests.md)。

## 实验记录：公开文章更新摘要（2026-12-22，默认关闭）

- **假设（要改善的用户结果/指标）**：读者能在文章页看到“这篇文章最近改了什么”的非敏感摘要，
  减少把修订版误当旧版分享；主要指标为文章页更新记录曝光、更新文章回访与摘要接口延迟，
  基线为无更新记录时的文章页。**护栏指标（零回归/安全/SEO/PWA）**：开关关闭时
  `GET /api/posts/{slug}/updates` 返回 404 且现有文章详情/feed/SEO 输出不变；只从
  公开可见的版本快照生成字段名与正文行数差，不返回历史标题/正文/草稿编辑；
  feed 的 Atom `<updated>`、JSON Feed `date_modified` 仍跟随 `updated_at`，
  RSS `<pubDate>` 仍保持发布时间。
- **开关**：后端 `POST_UPDATES_ENABLED=false`；前端 `NUXT_PUBLIC_POST_UPDATES_ENABLED`
  默认关闭（空/off）。关闭即恢复原有文章页与公开 API。
- **验证路径**：`backend/nova/tests/content/test_post_updates.py` 覆盖默认关闭、草稿/定时
  前置编辑隔离、字段与正文行数差摘要、旧 slug 重定向、恢复后的差异摘要、5 条上限与
  RSS/Atom/JSON feed 日期契约；前端 `tests/pages/posts/slug.spec.ts` 覆盖更新记录渲染与
  关闭/空/失败/切换文章隐藏；OpenAPI 与生成类型随 `just api-check` 校验；`just test-backend`、
  `just test-nuxt`、`just ci`。
- **指标观察窗口**：2027-01-19 至 2027-03-19；记录接口缓存/查询耗时、更新记录展示率与
  是否有误报噪音。**回滚步骤**：关闭前后端开关即恢复默认路径，不需要迁移回滚。
  **放弃条件**：更新记录噪音高、泄露担忧无法通过摘要字段收敛，或文章修订使用率过低。
  **清理日期**：2027-03-31（若保留则转为正式功能并移除实验命名）。

## 预览验证路径

当前部署只有单机 Oracle ARM64，不额外引入预览集群。实验验收采用：

1. `just ci`（前端 build、后端测试 / 覆盖率、迁移 / API / CSP 等完整门禁）；
2. 本地 production build + preview（可设实验环境变量）配合定向 Playwright 脚本验证开关
   开 / 关两条路径；
3. 需要 PR 的改动按仓库 PR 流程提交，PR 描述附上方实验模板；合并前保证开关关闭时行为
   与主分支一致。
