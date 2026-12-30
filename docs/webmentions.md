# Webmention 接收模块

默认关闭的最小 Webmention 接收与审核实验：验证外站页面确实链接到本站文章，
再把提及写入 `pending` 审核队列；不会自动发布，也不走评论审核的自动批准路径。
当前模块提供后端 API、前端发现标签、`/admin/webmentions` 审核页与默认关闭的显式发送端
（outbox）；仍没有自动发送或自动重试队列。

## 开启方式

```bash
# 后端
WEBMENTION_ENABLED=true
RATE_LIMIT_WEBMENTION_PER_MINUTE=10

# 前端（输出 <link rel="webmention" href="/api/webmentions">）
NUXT_PUBLIC_WEBMENTION_ENABLED=true

# 出站发送（可选，默认关闭，显式管理员触发）
WEBMENTION_OUTBOX_ENABLED=true
NUXT_PUBLIC_WEBMENTION_OUTBOX_ENABLED=true
```

两者都默认关闭；关闭时后端所有 Webmention 路由返回 404，前端不输出发现标签。
`SITE_URL` 必须与文章对外 URL 的 origin 一致（如 `https://blog.example`），目标
只接受 `SITE_URL` 下 `/posts/<slug>` 的已发布且已到发布时间的文章；草稿、定时未到期
或不存在的文章统一返回 404。

## 协议与端点

| 端点                                                               | 说明                                                                                                  |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------- |
| `POST /api/webmentions`                                            | `application/x-www-form-urlencoded` 的 `source` / `target`；同步验证                                  |
| `GET /api/webmentions/post/{post_id}`                              | 公开读取已 `approved` 的提及；不返回来源 IP                                                           |
| `GET /api/admin/webmentions?status=pending`                        | 管理员审核队列，支持 `status` 过滤与分页                                                              |
| `POST /api/admin/webmentions/{id}/moderate`                        | JSON `{"action":"approve"\|"reject","reason":"..."}`（管理员）                                        |
| `GET /api/admin/webmention-outbox`                                 | 管理员发送记录（可按 `sent`/`failed` 过滤、分页）                                                     |
| `POST /api/admin/webmention-outbox`                                | JSON `{"post_id":1,"target_url":"https://..."}`；显式发现并发送/重试                                  |
| `POST /api/admin/webmention-outbox/posts/{post_id}/resend`         | 显式向该文章所有当前 `status=sent` 的目标重发 Webmention（Update 通知）                               |
| `POST /api/admin/webmention-outbox/posts/{post_id}/retry-failed`   | 显式重试该文章当前所有 `status=failed` 的目标；不触碰已发送目标（metadata 标记 `retry_failed: true`） |
| `POST /api/admin/webmention-outbox/posts/{post_id}/delete-notices` | 文章取消发布后显式向已发送目标重发 Webmention（删除通知，来源页返回 404 触发接收端删除语义）          |
| `GET /api/admin/webmention-outbox/posts/{post_id}/candidates`      | 本地解析公开文章 Markdown 的外部链接候选（最多 100 个，含现有 outbox 状态/尝试次数）；不抓取外链页面  |
| `DELETE /api/admin/webmention-outbox/{outbox_id}`                  | 移除一条本地 outbox 尝试记录并写入 `webmention.delete` 审计；不会发送远端请求或撤回已发送通知         |

接收成功（新验证通过或重复提交）返回 `202`：

```json
{ "id": 1, "status": "pending", "duplicate": false }
```

重复提交由唯一约束 `(post_id, source_url)` 保证幂等，并按接收端 Update/Delete 语义重新验证
来源页：

- 来源仍链接目标文章时更新 `source_title`（保持原审核状态）；此前被系统标记移除的记录重新
  进入 `pending` 队列，不会绕过审核自动公开。
- 来源返回 `404`/`410` 或不再链接目标时，记录标记为 `rejected`，`reject_reason` 分别为
  `source_gone` / `source_link_removed`，并从公开提及列表移除；记录仍保留在管理审核队列。
- 已由管理员手动拒绝的记录保持原拒绝原因，重复提交不再抓取来源页。
- 来源暂时不可达或抓取校验失败时保留上次已验证状态，不因瞬时失败删除记录。

错误使用现有统一错误信封，可能为：

| 状态 | `error.message`               | 含义                                            |
| ---- | ----------------------------- | ----------------------------------------------- |
| 400  | `invalid_source`              | `source` URL 格式/端口/凭据非法                 |
| 400  | `invalid_target`              | `target` 不在 `SITE_URL` 或不是 `/posts/<slug>` |
| 404  | `target_not_found`            | 文章不存在、未发布或尚未到发布时间              |
| 422  | `source_unverifiable`         | 来源不可公开访问、超限、非 HTML 或重定向非法    |
| 422  | `source_does_not_link_target` | 已抓取来源 HTML，但未找到指向目标文章的链接     |
| 422  | `source_must_be_external`     | 来源与本站同源，拒绝自提及                      |
| 429  | 限流                          | 超过 `RATE_LIMIT_WEBMENTION_PER_MINUTE`         |

## 验证与 SSRF 边界

实现位于 `app/services/webmentions.py`：

- 只接受 `http`/`https`；来源禁止用户名/密码、控制字符、反斜杠，且只允许默认端口
  `80/443`；来源与目标必须不同源。
- DNS 解析后检查**所有**返回地址：仅允许公网单播地址；私网、回环、链路本地（含
  `169.254.169.254`）、CGNAT、组播、保留、未指定、文档网段及 IPv4-mapped 私网地址
  全部拒绝；`localhost`、`.localhost`、`.local`、`.internal` 主机直接拒绝。
- 实际连接固定到已校验的 IP，同时保留原始主机名做 TLS SNI 与证书校验，避免 DNS
  rebinding 把请求导向内网；HTTP 请求显式发送原 `Host` 头。
- 最多跟随 3 次重定向，每一跳都重新解析目标并重新执行上述校验；超时 5 秒、最多读取
  512 KiB，只接受 `text/html` / `application/xhtml+xml`。
- 用标准库 HTMLParser 收集 `href`/`src`，相对链接按最终 URL 解析后与目标匹配（忽略
  fragment、query 与尾斜杠）；仅保存 `<title>`（折叠空白、截断 300 字符），不保存来源
  正文。

## 审核与限流记录

- 接收端点按客户端 IP 使用独立桶 `RATE_LIMIT_WEBMENTION_PER_MINUTE`（默认 10/分钟）；
  配置 `VALKEY_URL` 时经现有共享限流器跨 worker 生效，未配置时退回进程内桶。管理端
  列表/审核分别使用 `RATE_LIMIT_READ` / `RATE_LIMIT_WRITE`。
- 新提及记录提交来源 IP（`source_ip`，仅管理员审核队列可见）、抓取到的标题和 UTC 时间。
- 只有管理员调用 `moderate` 且 `action=approve` 后，`GET /api/webmentions/post/{post_id}`
  才会返回该提及；拒绝会保存 `status=rejected` 与 `reject_reason`。审核成功写入
  审计日志 `webmention.approve` / `webmention.reject`（含操作者与原因）。
- 该队列与文章评论独立：Webmention 不会创建评论、不会触发评论自动批准，也不会绕过
  评论审核策略。

## 管理端与文章页展示

- 审核界面位于 `/admin/webmentions`，仅在前端 `NUXT_PUBLIC_WEBMENTION_ENABLED=true` 时出现在
  管理员侧栏；需与后端 `WEBMENTION_ENABLED=true` 配对，否则页面显示未开启提示且不请求接口。
- 队列默认筛选 `pending`，可切换已通过 / 已拒绝 / 全部、刷新与分页；每行展示文章来源、
  标题、URL、来源 IP、状态与拒绝原因，可执行通过 / 拒绝（可选原因）并写审计日志
  `webmention.approve` / `webmention.reject`。
- 文章页仅在前端开关开启时请求 `GET /api/webmentions/post/{post_id}` 并展示已 `approved`
  的提及；链接使用 `target="_blank"` 与 `rel="noopener noreferrer nofollow ugc"`，只展示
  来源标题与域名，不展示 `pending`/`rejected` 或来源 IP。开关关闭时不请求、不渲染。

## 出站 Webmention 发送（outbox）

- 默认关闭，需要后端 `WEBMENTION_OUTBOX_ENABLED=true` 且前端
  `NUXT_PUBLIC_WEBMENTION_OUTBOX_ENABLED=true`；没有开关时所有 outbox 路由返回 404，
  管理员侧栏不出现“Webmention 发送”入口。
- 管理页 `/admin/webmention-outbox` 要求填写文章 ID 与外部目标 URL 并勾选确认后才允许
  点击发送；不会在发布文章时自动发送，也不会后台爬取链接。每次点击都是显式管理员操作。
  历史列表支持 `status` 与 `post_id` 筛选（管理页提供文章 ID 筛选输入，按回车或失焦刷新），
  分页与总数均按筛选后的集合计算。
- 发送流程：校验目标为外部 `http(s)`、默认端口（80/443）且禁止本机/私网域名；SSRF 安全
  抓取目标页（固定已校验公网 IP、保留 SNI/证书校验、逐跳重定向校验、5 秒超时、512 KiB
  上限）；从响应 `Link: ...; rel="webmention"` 或 HTML `<link>/<a rel="webmention">` 发现
  端点并再次执行同样校验；向端点 POST
  `application/x-www-form-urlencoded` 的 `source=/posts/<slug>` 与 `target`。只接受端点
  2xx 为成功，重定向或非 2xx 记为失败；不自动重试。
- 每对 `(post_id, target_url)` 只保留一条 `webmention_outbox` 记录；重复提交/点击“重试”
  会累加 `attempts` 并刷新 `status`、`endpoint_url`、`response_status`、`last_error` 与
  时间。管理 API 使用 `RATE_LIMIT_WRITE` 限流，每次尝试写审计日志 `webmention.send`。
- 失败详情只保存受控错误码（如 `no_webmention_endpoint`、`endpoint_rejected_410`、
  `target_unverifiable`），不在错误字段保存目标标题或正文；外发 URL 只包含来源文章 URL
  与目标 URL。
- 更新通知：`POST /api/admin/webmention-outbox/posts/{post_id}/resend` 仅选择该文章当前
  `status=sent` 的目标，逐个重新发现端点并提交 `source=/posts/<slug>` 与目标 URL，让接收端
  按重复提交语义重新验证并更新记录；每次尝试仍递增对应 outbox 行的 `attempts`、刷新状态与
  时间，并写 `webmention.send` 审计（metadata 标记 `resend: true`）。没有已成功目标时返回
  `attempted: 0`；不会自动触发。
- 批量重试失败目标：`POST /api/admin/webmention-outbox/posts/{post_id}/retry-failed`
  仅选择该公开文章当前 `status=failed` 的目标并逐个重新发送（按 outbox 行 id 升序），不触碰
  已发送目标；每次尝试仍递增 `attempts`、刷新状态与时间并写 `webmention.send` 审计
  （metadata 标记 `retry_failed: true`）。没有失败目标时返回 `attempted: 0`；管理页提供
  需文章 ID 与显式确认的“重试失败目标”表单。
- 管理页 `/admin/webmention-outbox` 的“重新通知已发送目标”表单要求文章 ID 与显式确认，
  提交后展示成功/失败计数并刷新记录。
- 候选扫描：`GET /api/admin/webmention-outbox/posts/{post_id}/candidates` 复用内容健康检查的
  本地 Markdown 渲染与链接提取（排除同站、相对链接、代码块/行内代码与非法 URL），返回去重后
  最多 100 个外部链接及其当前 outbox 状态/尝试次数。管理页“扫描文章外链”按钮加载候选，
  点击即填入目标 URL 输入框；扫描不发出任何网络请求，发送仍需显式确认。
- 历史清理：`DELETE /api/admin/webmention-outbox/{outbox_id}` 仅移除一条本地发送记录并以
  `webmention.delete` 写入审计；不会撤回已送达目标站的提及，也不会自动重发。管理页每行提供
  带确认的“移除”按钮，成功/失败提示与列表刷新沿用现有操作反馈。
- 删除通知：文章必须先取消发布（仍公开时返回 422），再调用
  `POST /api/admin/webmention-outbox/posts/{post_id}/delete-notices`；它复用
  `send_webmention` 向已成功送达过的目标（`status=sent`，或保留 `endpoint_url` 的
  `status=failed` 目标——后续删除通知失败后可直接再次调用重试）重发 source/target，外部接收端
  重新抓取来源页得到 404 后按 Update/Delete 语义移除提及。每次尝试仍更新 outbox 行并写
  `webmention.send` 审计（metadata 标记 `delete_notice: true`）。管理页提供带确认的“发送删除
  通知”表单。文章删除仍会清理 outbox 行，因此应在删除前显式发送；没有任何已送达目标时返回
  `attempted: 0`。

## 当前限制

- 接收端已按上述规则处理重复提交的 Update/Delete 语义；发送端支持管理员显式触发的单目标
  发送/重试、按文章批量重发 Update 通知、按文章批量重试失败目标，以及取消发布后批量发送
  删除通知，但仍未实现自动（定时/事件触发）Update/Delete 通知或自动重试队列；文章删除会
  清理 outbox 行，删除通知需在删除前显式发送。也未实现 Vouch 或签名验证。如需公开大规模
  接入需继续评估反垃圾与审核负担。
- `webmentions` 与 `webmention_outbox` 已纳入管理员便携 JSON 备份/恢复（按文章 slug 与
  URL 自然键 upsert；导出含 `source_ip`/`source_title`，仅超级管理员可下载）。恢复只
  还原记录的审核/发送状态，不会重新抓取来源页或触发外发；恢复后仍由管理员显式操作。
