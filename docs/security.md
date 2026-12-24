# 安全头与内容安全策略

本文档记录 HTTP 安全头、CSP、认证边界、审计与缓存策略。实现位置：

| 来源           | 位置                                                          |
| -------------- | ------------------------------------------------------------- |
| 后端 API       | `backend/nova/app/middleware/security.py`                     |
| 前端 SSR HTML  | `frontend/aura/server/plugins/csp.ts` + `server/utils/csp.ts` |
| 边缘反向代理   | `infra/caddy/Caddyfile`                                       |

## CSP

### 前端 HTML

Nuxt 4 移除了 `csp` 配置，策略由 nitro `render:html` 钩子逐请求生成：

1. 生成一次性 nonce（`randomBytes(18).toString("base64url")`）；
2. 为 SSR 内联 `<script>`（importmap、主题 bootstrap、JSON-LD、Nuxt 载荷）写入同一 nonce；
3. 响应头写入对应 `Content-Security-Policy`。

```text
default-src 'self'
script-src 'self' 'nonce-<n>'
style-src 'self' 'unsafe-inline'
img-src 'self' data: blob: https:
font-src 'self' data:
connect-src 'self' [apiUrl]
object-src 'none'
base-uri 'self'
frame-ancestors 'none'
form-action 'self'
```

取舍：

- `script-src` 无 `'unsafe-inline'`，内联脚本必须持 nonce；同源 Vite bundle 走 `'self'`。
- `style-src 'unsafe-inline'` 保留，因为 KaTeX/Mermaid 在浏览器运行时注入样式。
- 图标通过 `@iconify/vue/offline` 构建期打包，不访问第三方 CDN；无第三方脚本，SRI 不在范围内。
- 开发模式额外放宽 `'unsafe-inline'`/`'unsafe-eval'` 与本地 ws/http 以便 HMR；生产不受影响。

### 后端 API

API 只返回 JSON 与开发文档页，保守基线允许 Swagger UI / ReDoc 的 CDN 脚本：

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

### 安全头

Caddy 边缘、后端与 Nuxt 统一设置基线头：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: strict-origin-when-cross-origin`、`Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()`、`Cross-Origin-Opener-Policy: same-origin`、`Strict-Transport-Security: max-age=31536000; includeSubDomains`。

不发送已废弃的 `X-XSS-Protection`：现代浏览器已移除旧版审计器，OWASP/MDN 建议完全省略。预览路径（`/preview`、`/preview/*`）在 Caddy 与 Nuxt 两侧都改用 `Referrer-Policy: no-referrer`，避免路径中的预览 token 通过 Referer 泄露。

后端中间件用 `setdefault` 施加基础头，不覆盖路由显式设置的值（如导出响应的 `Content-Disposition`）。

## 认证与受众分离

系统使用同一签名密钥（HS256，`JWT_SECRET_KEY`）签发 JWT，通过 `aud` claim 隔离权限：

| 凭据         | 签发源                                             | `aud` claim     | 可访问                                              |
| ------------ | -------------------------------------------------- | --------------- | --------------------------------------------------- |
| Admin token  | `POST /api/admin/login`（用户名+密码）             | 无              | `/api/admin/*`（按 `role` 区分 superuser/editor）   |
| Reader token | `POST /api/reader/register` / `login`（邮箱+密码） | `x-blog-reader` | `/api/reader/*`                                     |

关键规则（实现见 `app/auth.py`）：

- Admin 守卫拒绝任何带 `aud` 的 token，读者 token 无法访问 admin 端点。
- Reader 守卫只接受 `aud=x-blog-reader`，admin token 无法冒充读者。
- 读者账户独立存于 `reader_accounts`；`token_version` 支持改密后即时吊销；密码使用 bcrypt。
- 注册与登录使用独立限流桶 `RATE_LIMIT_REGISTER_PER_MINUTE` / `RATE_LIMIT_AUTH_PER_MINUTE`（默认值见 [deployment.md](./deployment.md)）。
- Admin 与 Reader 均支持 TOTP 2FA：密码通过后只发短期 challenge token（`aud=x-blog-admin-2fa` / `x-blog-reader-2fa`），验证码步骤才发正式 token；recovery codes 只存 SHA-256，一次性使用。
- 启用 2FA 或仅使用 Passkey 的读者，密码重置与邮箱变更确认都不会直接签发登录态，必须重新登录并完成第二因素；密码重置会清理未完成 Passkey challenge 及未确认的邮箱变更链接，改密会吊销已有 Passkey 并清理未确认的邮箱变更链接。admin 2FA 的 setup/enable/disable 需要当前密码与有效验证码。管理员丢失验证器和 recovery codes 时仅可本地执行（开发机 `just reset-admin-2fa <username>`；Compose 部署 `docker compose exec -T backend python scripts/reset_admin_2fa.py <username> --yes`）。
- `/api/reader/*` 为私有端点，默认 `Cache-Control: no-store`。

### Passkeys

管理员可以注册 WebAuthn passkey 并通过 `POST /api/admin/passkeys/login/*` 免密
登录；密码 + TOTP 仍是回退路径，Passkey 管理需要当前密码并在启用 TOTP 时附加第二因素。
读者可以注册 passkey 作为密码之后的第二因素
（`POST /api/reader/login/2fa/passkey/*`），同一读者可同时保留 TOTP。挑战一次性
存储、要求 user verification，凭据按账号隔离并写入管理员审计日志。完整流程、配置
与安全边界见 [passkeys.md](./passkeys.md)。公开的 `llms.txt`、Markdown 文章/页面与只读
MCP 接口的边界见 [agent-surface.md](./agent-surface.md)。默认关闭的 Webmention 接收端点及其
SSRF 防护、来源验证、审核队列与显式出站发送端见 [webmentions.md](./webmentions.md)。
默认关闭的 AI 翻译草稿、摘要建议与审阅建议仅通过管理员显式确认调用远程 HTTPS 模型 API，
API key 只存后端且不写日志/审计元数据，翻译只落为未发布草稿、摘要建议只返回编辑器待人工
应用保存、审阅建议仅展示不修改文章；可信局域网 HTTP 端点需显式设置
`AI_TRANSLATION_ALLOW_INSECURE_HTTP=true`，详见 [translations.md](./translations.md)。

默认关闭的发布版本 manifest 实验只在管理员显式操作时使用后端 Ed25519 私钥为已发布文章的
公开字段与正文哈希签名；私钥只存环境变量，不入库、不返回、不写日志/审计/响应，公开
keyring 仅暴露历史与当前公钥，manifest 只存公开元数据与 SHA-256，不包含正文、评论或读者
数据。本地发布账本复用同一密钥签名连续的发布事件，仅保存公开 slug、版本与 SHA-256，不接
入公链、钱包或外部网络服务，并在文章删除后保留哈希链历史。签名仅证明密钥持有者签过该规范化
载荷，不证明内容真实性或服务器时钟准确性，详见
[publication-manifests.md](./publication-manifests.md)。

## 管理员审计日志

安全敏感写操作写入 `audit_logs`，通过仅管理员可访问的 `GET /api/admin/audit-logs` 查询，前端在 `/admin/audit`。

- 覆盖：备份/媒体归档恢复、媒体删除/清理、文章/页面删除、预览链接管理、管理员与角色变更、站点设置、文章批量修改等。
- 每条记录 UTC 时间、操作者 id/角色快照、稳定 action key、目标摘要与脱敏且限长的 JSON 元数据。
- 写入前过滤 password/token/secret/authorization/cookie 字段及 JWT/Bearer 字符串；预览 token、密码等凭据不入库。
- 仅成功提交后记录；列表支持 action、目标摘要包含关键词（`target`，大小写不敏感且转义通配符）、操作者、日期范围筛选，`limit` 1–100，按 `(created_at, id)` 倒序。
- `GET /api/admin/audit-logs/export` 以相同筛选条件导出最新 5000 条以内的审计事件 JSON
  （`schema_version=xblog.audit-log-export.v1`，含 `exported_at`、回显筛选条件、`total`、
  `returned`、`truncated` 与 `items`）；前端 `/admin/audit` 提供“导出 JSON”按钮，截断时
  提示缩小筛选范围。导出仍仅管理员可访问并受只读限流约束。
- 审计表无外键级联，不进入内容备份快照。

## HTTP 缓存

默认 API 响应为 `Cache-Control: no-store`（`app/middleware/cache.py`）。公开 GET 端点显式选择缓存（`app/core/conditional.py`）：

- 强 ETag + `Cache-Control: public, max-age=60`；匹配 `If-None-Match` 时返回 304 并带同一 ETag。
- 覆盖：RSS/Atom/JSON Feed/sitemap、`/api/posts` 列表及 archive/popular/related/adjacent、`/api/series` 列表与详情、`/api/categories`、`/api/tags`。
- 不可缓存（保持 `no-store`）：admin、`GET /api/posts/{id}`（实时计数）、`POST .../view|like`、搜索、评论。
- Nuxt 代理（`server/routes/api/[...path].ts`、`server/utils/proxyFeed.ts`、feed/sitemap 路由）必须透传 `If-None-Match` 以及上游的 `ETag`/`Cache-Control`/状态码。

## 验证

- 单元测试：`frontend/aura/tests/server/csp.spec.ts`、`frontend/aura/tests/server/healthz.spec.ts`、`backend/nova/tests/platform/test_errors.py`。
- Caddy 校验：`just caddy-check`（同时覆盖 `/preview` 路由与安全头）。
- 浏览器验证：`cd frontend/aura && pnpm test:e2e e2e/csp.spec.ts`，覆盖 nonce、无 `'unsafe-inline'`、零 CSP 违规与暗色主题 bootstrap/JSON-LD。
