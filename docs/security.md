# X-Blog 安全头与内容安全策略 (CSP)

本文档记录 X-Blog 全站的安全响应头与 Content-Security-Policy 现状、设计取舍与验证方式。

## 覆盖范围

系统有两个提供 HTTP 响应的来源，各自携带独立的安全头：

| 来源          | 位置                                                          | 说明                                                                      |
| ------------- | ------------------------------------------------------------- | ------------------------------------------------------------------------- |
| 后端 API      | `backend/nova/app/middleware/security.py`                     | FastAPI 返回的 JSON/`/docs`；通过 `add_security_headers` 中间件逐响应设置 |
| 前端 SSR HTML | `frontend/aura/server/plugins/csp.ts` + `server/utils/csp.ts` | Nuxt 渲染的文档页面；通过 nitro `render:html` 钩子逐请求设置              |

## 前端 HTML 的策略

Nuxt 4 移除了 `csp` 配置项，因此策略由 nitro 插件在 `render:html` 钩子中发出：

1. 为每个请求生成一次性 nonce（`randomBytes(18).toString("base64url")`）；
2. 把所有 SSR 内联 `<script>`（importmap、主题 bootstrap、JSON-LD、Nuxt 载荷）打上
   `nonce="<nonce>"`；
3. 在响应头写入嵌入同一 nonce 的 `Content-Security-Policy`。

```text
default-src 'self'
script-src 'self' 'nonce-<n>'      # 无 'unsafe-inline'：内联脚本必须持有 nonce
style-src 'self' 'unsafe-inline'   # KaTeX/Mermaid 在浏览器运行时注入 <style>/style=""
img-src 'self' data: blob: https:
font-src 'self' data:
connect-src 'self' [apiUrl]                    # 图标已离线打包，无第三方 CDN
object-src 'none'
base-uri 'self'
frame-ancestors 'none'
form-action 'self'
```

### 设计取舍

- **`script-src` 无 `'unsafe-inline'`**：这是本次加固的核心。内联脚本（含 Nuxt
  载荷）只有在持有每请求 nonce 时才执行；同源 Vite 打包产物走 `'self'`。
- **`style-src 'unsafe-inline'` 是刻意保留的**：KaTeX 与 Mermaid 在浏览器端运行时
  注入 `<style>` 标签与 `style=""` 属性。内联样式是比内联脚本更低的风险类别（不执行
  代码），且方案经过浏览器验证（`e2e/csp.spec.ts`）。
- **`connect-src` 不需要 iconify 图标 API**：`components/Icon.vue` 使用
  `@iconify/vue/offline`，图标已在构建期打包进客户端 bundle（
  `scripts/generate-lucide-icons.mjs` 从 `@iconify-json/lucide` 生成仅含所用图标的
  精简子集）。渲染在内联 `<svg>` 完成，没有对 `api.iconify.design` 等第三方 CDN
  的运行时连接，因此 `connect-src` 可保持严格为 `'self'`。
- **SRI 不在范围内**：所有脚本/样式均为同源 Vite 打包产物，没有第三方 CDN 引用，
  SRI 针对的 CDN 篡改威胁模型不成立（记录为范围取舍而非缺口）。
- **开发模式放宽**：`import.meta.dev` 下额外允许 `'unsafe-inline'`/`'unsafe-eval'`
  以及 `ws://localhost:*`/`http://localhost:*`，保证 vite HMR 可用；生产构建不受影响。

### 其余安全头（前端 HTML）

与后端一致的基础头集合（`server/utils/csp.ts` 的 `HTML_SECURITY_HEADERS`）：

- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`（结合 CSP 的 `frame-ancestors 'none'`）
- `X-XSS-Protection: 1; mode=block`
- `Referrer-Policy: strict-origin-when-cross-origin`
- `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()`
- `Cross-Origin-Opener-Policy: same-origin`
- `Strict-Transport-Security: max-age=31536000; includeSubDomains`

## 后端 API 的策略

API 不渲染用户 HTML（只返回 JSON 与开发用 Swagger UI / ReDoc 文档页），所以策略是
保守基线而不是前端那样的严格 nonce 方案。`script-src 'unsafe-inline'` 仅用于让
CDN 托管的 Swagger UI / ReDoc 引导脚本（含内联配置对象）继续工作；本源上没有用户可控
脚本执行。

```text
default-src 'self'
script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com
style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com https://fonts.googleapis.com
font-src 'self' https://cdn.jsdelivr.net https://fonts.gstatic.com
img-src 'self' data: https://fastapi.tiangolo.com
connect-src 'self'
object-src 'none'
frame-ancestors 'none'
base-uri 'self'
form-action 'self'
```

后端其余头（`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Opener-Policy`、
nosniff、XFO、XSS、HSTS）与前端一致，由 `add_security_headers` 中间件通过
`setdefault` 施加——路由显式设置的头（如 CSV 导出的 `X-Content-Type-Options` /
`Content-Disposition`）不会被覆盖。

## 认证与受众分离（Admin / Reader）

 里程碑。系统有两类 JWT，使用同一签名密钥（HS256，
`JWT_SECRET_KEY`），靠 **`aud` claim（受众）** 严格区分：

| 凭据         | 签发源                                             | `aud` claim     | 可访问                                              |
| ------------ | -------------------------------------------------- | --------------- | --------------------------------------------------- |
| Admin token  | `POST /api/admin/login`（用户名+密码）             | 无（legacy）    | `/api/admin/*`（按 `role` 细分为 superuser/editor） |
| Reader token | `POST /api/reader/register` / `login`（邮箱+密码） | `x-blog-reader` | `/api/reader/*`                                     |

**防横向冒充的关键设计**（`app/auth.py`）：

- 读者 token 恒带 `aud=x-blog-reader`；`get_current_user`（admin 守卫）对携带该
  `aud` 的 token **直接拒绝**——即使 `sub`（reader_account.id）恰巧与某个
  `users.id` 相等，读者凭据也永远无法在 admin 端点通过认证。
- `get_current_reader` 解码时以 `audience="x-blog-reader"` 校验：token 带 `aud`
  则必须匹配，否则解码失败返回 401。legacy admin token（无 `aud`）不满足
  `aud == x-blog-reader`，同样无法冒充读者。
- 读者账户存于独立表 `reader_accounts`（与 `users` 分离），bcrypt 密码哈希复用
  `auth.get_password_hash`；`token_version` 支持改密后即时吊销 token。
- 注册走独立且更严的限流桶 `RATE_LIMIT_REGISTER_PER_MINUTE`，
  登录复用 `RATE_LIMIT_AUTH_PER_MINUTE`（默认值见 [deployment.md](./deployment.md#限流与可信代理)），防开放注册被滥用。
- 管理员和读者都支持 TOTP 2FA。启用后，密码登录只返回短期的 2FA challenge
  token（`aud=x-blog-admin-2fa` / `x-blog-reader-2fa`），验证码步骤才换取正式
  访问令牌；admin 守卫拒绝任何带 `aud` 的 token，challenge 不能直接访问 API。
- 读者密码重置不会绕过 2FA：启用 2FA 的账号重置后必须重新用新密码和 TOTP
  登录；管理员 2FA 的 setup/enable/disable 也需要当前密码和有效验证码。
- 两类账号启用 2FA 时都会生成一次性 recovery codes，数据库只存 SHA-256
  哈希；登录第二步可输入 TOTP 或一条 recovery code，使用后立即失效。
- 管理员同时丢失验证器和全部 recovery codes 时，只能在服务器本地执行
  `just reset-admin-2fa <username>`（直连数据库、无 HTTP 通道）；它会清除
  该账号的 TOTP 状态，但不会吊销现有会话。

**不可缓存**：`/api/reader/*` 属于私有端点，默认保持 `Cache-Control: no-store`
（默认策略），不允许共享缓存存放读者身份/书签数据。

## 管理员审计日志（Audit Log）

安全敏感的管理写操作会持久化到 `audit_logs` 表，并可通过仅管理员可访问的
`GET /api/admin/audit-logs` 查询，前端页面位于 `/admin/audit`（侧边栏“审计日志”）。

- 覆盖操作包括：内容备份恢复、媒体归档恢复、媒体单删/批量删除/未引用清理、
  文章删除、页面删除、预览链接生成/撤销、管理员用户与角色变更、站点设置变更、
  文章批量状态/分类标签修改。
- 每条事件记录：UTC 时间戳（naive UTC，与全站时间契约一致）、操作者 id 与角色快照、
  稳定的 action key、自然键目标摘要（slug/title/path/用户名等），以及经过脱敏与限长
  的 JSON 元数据。
- 元数据写入前会过滤包含 password/token/secret/authorization/cookie 等字段，并清除
  JWT/Bearer 形式的字符串；预览链接的 token、密码等凭据不会进入审计记录。
- 只有在写操作成功提交后才记录事件；校验失败、409 冲突、404 等失败尝试不会记为成功。
- 列表接口只允许管理员角色访问，支持按 action、操作者 id、日期范围筛选，按
  `(created_at, id)` 最新优先确定性排序，`limit` 限制在 1–100。
- 审计记录独立于内容与账号表（无外键级联），因此管理员删除、内容删除与内容备份恢复
  都不会删除历史审计记录；审计记录也不会进入内容备份快照（见 `backup.md`）。

## HTTP 缓存策略（Cache-Control / 条件请求）

默认情况下每条 API 响应都是 `Cache-Control: no-store`
（`backend/nova/app/middleware/cache.py`，路由未声明缓存策略时施加），避免共享
缓存存放私有/动态数据。**可缓存的公开 GET 端点显式选择缓存**，通过
`app/conditional.py` 的 `conditional_response` / `conditional_json`：

- 响应带**强 ETag**（响应体的确定性哈希）与 `Cache-Control: public, max-age=60`；
- 客户端携带匹配的 `If-None-Match` 重校验时返回 **304（空响应体）**，并携带同一
  ETag 与 Cache-Control（刷新已存副本的新鲜度窗口）；
- 覆盖：RSS/Atom/sitemap（原有行为统一到该辅助函数）、`/api/posts`
  列表与 archive/popular/related/adjacent、`/api/series` 列表与详情、
  `/api/categories`、`/api/tags`（列表与单项）。

**不可缓存（保持 `no-store`）**：admin 私有端点、`GET /api/posts/{id}` 详情（携带
实时 views/likes 计数）、`POST .../view|like` 写时读端点、搜索、评论。

前端 Nuxt 作为 API 与 feed 的边缘，代理需要透传这些头（`If-None-Match` 请求头 +
后端返回的 `ETag`/`Cache-Control`/状态），否则客户端永远拿不到 304：
`server/routes/api/[...path].ts`（通用代理）与 `server/utils/proxyFeed.ts` +
`server/routes/rss/*.xml.ts|sitemap.xml.ts`（feed/sitemap 代理）。

## 验证

- **单元测试**：`frontend/aura/tests/server/csp.spec.ts`（nonce 注入、策略构建、
  开发放宽、离线图标不依赖 iconify CDN、apiUrl 放行）；`backend/nova/tests/test_errors.py`
  （后端安全头与 `/docs` CSP 放行回归）。
- **浏览器验证（关键）**：`frontend/aura/e2e/csp.spec.ts` 提供 live-browser
  验证（曾因无法在真实浏览器验证而推迟本项）：断言 CSP 头带 nonce、所有内联
  脚本携带该 nonce、`script-src` 无 `'unsafe-inline'`；首页与含 KaTeX/Mermaid 的文章页
  **零 CSP 违规控制台错误**；暗色主题 bootstrap 内联脚本在策略下真实执行（暗色模式
  生效）且 JSON-LD 完整。
- 运行方式：`cd frontend/aura && pnpm test:e2e e2e/csp.spec.ts`（CI 的 `e2e-test`
  job 在真实浏览器与 PostgreSQL 后端下运行全部 e2e）。
