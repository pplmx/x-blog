# 实验与功能开关约定

X-Blog 的前沿探索默认通过可回滚的功能开关推进；没有开关、没有指标、没有退出路径的改动不进入
`main`。本文件是实验流程与开关约定的权威来源。

## 开关约定

- 前端实验开关使用 `NUXT_PUBLIC_EXPERIMENTS_<NAME>` 环境变量，在 `nuxt.config.ts` 的
  `runtimeConfig.public` 显式声明默认值（空 / off），并通过
  `useExperimentFlag("<name>")`（`composables/useExperiments.ts`）读取。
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
- 开关：`NUXT_PUBLIC_EXPERIMENTS_<NAME>`（默认 off）
- 验证路径：本地 production build/preview + 定向 Playwright + `just ci`（必要时 PR 预览）
- 指标观察窗口：
- 回滚步骤：关闭开关即恢复默认路径；不可回滚的副作用不得依赖开关
- 放弃条件：
- 清理日期：
```

## 当前实验：导航体验（Speculation Rules + View Transitions）

- **假设**：在内容页链接上按需预渲染、用跨文档 View Transitions 过渡页面，可以缩短读者
  感知的导航延迟 / INP，而不增加无效请求或写操作。
- **开关**：`NUXT_PUBLIC_EXPERIMENTS_NAVIGATION=1`。关闭时页面不输出任何
  `<script type="speculationrules">`、不加载 `/experiments/view-transitions.css`，保持
  现有 SSR 导航行为。
- **启用时**：
    - `utils/navigationExperiment.ts` 生成 Speculation Rules：只对
      `/`、`/posts/*`、`/series/*`、`/pages/*`、`/archive`、`/categories/*`、
      `/tags/*`、`/authors/*` 的链接以 `eagerness: "moderate"` 预渲染，并显式排除
      `/admin*`、`/account*`、`/login*`、`/search*`、`/preview*`、`/api/*`。
    - 规则以 inline `<script type="speculationrules">` 注入；现有 CSP 响应头 / HTML 处理
      插件（`server/plugins/csp.ts`）会为它补上每请求 nonce，无需放宽 `script-src`。
    - `public/experiments/view-transitions.css` 声明 `@view-transition { navigation: auto; }`，
      并在 `prefers-reduced-motion: reduce` 下关闭过渡动画。浏览器不支持时自动退化。
- **预渲染副作用防护**：
    - 文章页的浏览量、阅读历史与续读恢复通过 `utils/pageActivation.ts` 的
      `whenPageActive()` 延迟到页面真正激活（`document.prerendering === false` +
      `prerenderingchange`）后才执行；未被读者打开的预渲染页不会刷计数，离开页面时取消回调。
    - 管理端、账号、登录、搜索与预览页面被规则排除，且这些页面不做会被预渲染触发的写操作。
- **验证与指标**：
    - 现有 Web Vitals beacon（`xblog_web_vital_{lcp,inp,cls,ttfb}_*`）与 Prometheus/Grafana
      面板对比开关前后；再用 `just load-test` / 首屏测量脚本记录 TTFB、LCP、INP。

    - 本地启用预览：

      ```bash
      cd frontend/aura
      NUXT_PUBLIC_EXPERIMENTS_NAVIGATION=1 pnpm build
      NUXT_PUBLIC_EXPERIMENTS_NAVIGATION=1 pnpm preview --port 34567
      ```

      用临时 SQLite 后端做一次真实浏览并确认 DevTools 中 `document.prerendering` 的预渲染
      行为、计数只发生一次；`just ci` 等回归保持通过。

    - 若导航指标无可见改善，或出现重复计数 / 错误预渲染，直接关闭开关并移除实验代码；不做
      SPA 化改造作为替代。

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

## 预览验证路径

当前部署只有单机 Oracle ARM64，不额外引入预览集群。实验验收采用：

1. `just ci`（前端 build、后端测试 / 覆盖率、迁移 / API / CSP 等完整门禁）；
2. 本地 production build + preview（可设实验环境变量）配合定向 Playwright 脚本验证开关
   开 / 关两条路径；
3. 需要 PR 的改动按仓库 PR 流程提交，PR 描述附上方实验模板；合并前保证开关关闭时行为
   与主分支一致。
