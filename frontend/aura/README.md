# Aura

The Nuxt 4 frontend for X-Blog.

## Toolchain (Vite+)

The frontend toolchain is **Vite+** (`vite-plus`, the unified `vp` CLI) as the **outer
command**. One standalone `vite.config.ts` holds the Vite/Vitest config; `vp` manages the
package manager and owns the toolchain:

- `pnpm install` → `vp install` (delegates to the resolved package manager)
- `pnpm test` → `vp test` (bundled Vitest)
- `pnpm lint` / `pnpm check` / `pnpm format` → `vp lint` / `vp check` / `vp fmt` (Oxlint/Oxfmt)
- `pnpm build` / `pnpm dev` → `vp run nuxt:*` → Nuxt's own
  `nuxt build` / `nuxt dev` (Nitro/SSR build stays Nuxt's — the `vp` built-in
  `dev`/`build` are for plain Vite apps only)
- `pnpm typecheck` → `tsc --runExternalCode --noEmit -p tsconfig.typecheck.json`
  (TypeScript native compiler + `@vue/content-mapper` for `.vue` files).
  For editor support install the **TypeScript 7 (Native Preview)** extension;
  `.vscode/settings.json` enables `js/ts.experimental.useTsgo` and points
  `js/ts.customConfigFileName` at `tsconfig.typecheck.json`.

Oxlint lints `.vue` `<script>` only, not the template (accepted tradeoff of the
Biome→Oxlint switch).

## Development

```bash
# Install dependencies
pnpm install

# Start dev server (port 34567)
pnpm dev
```

前端自带同源 API 代理（`server/routes/api/[...path].ts`）：浏览器只请求 Nuxt 自身的
`/api/**`，由 Nuxt 服务端转发到后端（默认目标 `http://localhost:18888`）。因此**开发时
不要设置 `NUXT_API_URL`** —— 该变量会被注入浏览器端 `runtimeConfig.public.apiUrl`，使
浏览器绕过代理跨源直连后端并触发 CORS 预检；一旦用局域网 IP（如
`http://<主机IP>:34567`）访问站点，所有接口都会 `Failed to fetch`
（详见 `docs/deployment.md`「本地分离部署」）。无论用 `localhost` 还是 IP 访问，走同源
代理都不产生跨域。

后端在别的机器上时，用服务端专属变量指定代理转发目标（不会注入浏览器端）：

```bash
echo "NUXT_PROXY_TARGET=http://<后端IP>:18888" > .env
```

## Environment Variables

| Variable                                   | Default                  | Description                                                                                      |
| ------------------------------------------ | ------------------------ | ------------------------------------------------------------------------------------------------ |
| `NUXT_PROXY_TARGET`                        | `http://localhost:18888` | Nuxt 服务端代理转发的后端地址（不注入浏览器）                                                    |
| `FRONTEND_TRUSTED_PROXIES`                 | `*`（compose）/ 未设置   | 逗号分隔的可信代理 IP/CIDR，用于从 `X-Forwarded-For` 解析客户端 IP（仅服务端读取）               |
| `NUXT_SITE_URL`                            | `http://localhost:3000`  | 站点 URL（SEO/OG 等）；仅在 `nuxt build`/`nuxt dev` 启动时生效                                   |
| `NUXT_PUBLIC_SITE_URL`                     | 同 `NUXT_SITE_URL`       | 运行时覆盖 `runtimeConfig.public.siteUrl`（构建产物里生效，用于已构建镜像 / compose 生产环境）   |
| `NUXT_PUBLIC_WEBMENTION_ENABLED`           | 空（关闭）               | 为真时输出 `<link rel="webmention" href="/api/webmentions">`；需与后端 `WEBMENTION_ENABLED` 配对 |
| `NUXT_PUBLIC_WEBMENTION_OUTBOX_ENABLED`    | 空（关闭）               | 为真时管理员侧栏出现 Webmention 发送页；需与后端 `WEBMENTION_OUTBOX_ENABLED` 配对                |
| `NUXT_PUBLIC_AI_TRANSLATION_ENABLED`       | 空（关闭）               | 为真时文章编辑器出现“生成 AI 翻译草稿”按钮；需与后端 `AI_TRANSLATION_ENABLED` 配对               |
| `NUXT_PUBLIC_AI_SUMMARY_ENABLED`           | 空（关闭）               | 为真时文章摘要旁出现“AI 生成摘要”按钮；需与后端 `AI_SUMMARY_ENABLED` 配对                        |
| `NUXT_PUBLIC_AI_REVIEW_ENABLED`            | 空（关闭）               | 为真时文章编辑器出现“AI 审阅”按钮；需与后端 `AI_REVIEW_ENABLED` 配对                             |
| `NUXT_PUBLIC_PUBLICATION_MANIFEST_ENABLED` | 空（关闭）               | 为真时文章编辑器出现“签发版本 Manifest”面板；需与后端 `PUBLICATION_MANIFEST_ENABLED` 配对        |
| `NUXT_PUBLIC_POST_UPDATES_ENABLED`         | 空（关闭）               | 为真时文章页显示公开版本更新记录摘要（字段与正文行数差）；需与后端 `POST_UPDATES_ENABLED` 配对   |

## Build

```bash
pnpm build
pnpm preview
```
