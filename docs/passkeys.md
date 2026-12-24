# Passkeys（WebAuthn）

管理员和读者都可以使用 Passkey 免密登录；读者还可以注册 Passkey 作为 TOTP 之外的第二
因素（仍先验证密码）。两个登录页在浏览器支持 WebAuthn Conditional UI 时还会通过输入框
自动填充（passkey autofill）提供免密凭据建议。两类账号的凭据与 challenge 表隔离，密码 +
TOTP / 恢复码仍是管理员的回退路径，读者的密码 + TOTP / Passkey 第二因素也保持不变。实现位置：
`app/services/passkeys.py`、`app/routers/admin_passkeys.py`、
`app/routers/reader_passkeys.py`、`frontend/aura/composables/usePasskeys.ts`、
`frontend/aura/composables/useReaderPasskeys.ts`。

## 管理员流程与契约

- **注册**（需已登录管理员）：`POST /api/admin/passkeys/register/options` → 浏览器
  `navigator.credentials.create()` → `POST /api/admin/passkeys/register/verify`。
  凭据必须是可发现（resident/discoverable）密钥，且要求
  `userVerification: "required"`，因此后续可以无用户名登录。
- **登录**（无需密码）：`POST /api/admin/passkeys/login/options` → 浏览器
  `navigator.credentials.get()` → `POST /api/admin/passkeys/login/verify`。
  验证成功后签发与密码登录相同的 admin JWT；启用 2FA 的账号用 Passkey 登录时
  Passkey 的用户验证 + 私钥持有即构成多因素认证。
- **条件自动填充（Conditional UI）**：登录页挂载时检测
  `PublicKeyCredential.isConditionalMediationAvailable()`；支持时把用户名输入框设为
  `autocomplete="username webauthn"`，以 `mediation: "conditional"` 和 `AbortSignal`
  调用同一套 `/api/admin/passkeys/login/options` + `navigator.credentials.get()`。
  从自动填充选择 Passkey 后直接走 `/verify` 并完成登录；选择前取消/失败保持静默。点击
  显式 Passkey 按钮、提交密码或组件卸载会 abort 挂起的 conditional 请求。
- **管理**：`GET /api/admin/passkeys` 只列出当前管理员的凭据；`DELETE
  /api/admin/passkeys/{id}` 只能删除自己的凭据；注册和删除写入审计日志
  （`admin_passkey.register` / `admin_passkey.delete`）。注册与删除需要当前密码；若管理员
  已启用 TOTP，还必须同时提供有效的验证器或恢复码（step-up）。
- 密码 + TOTP 流程不变，删除所有 Passkey 也不会锁死后台；改密会同时清除该账号的 Passkey。

## 读者流程与契约

- **注册**（需已登录读者 + 当前密码，启用 TOTP 时另需 `code`）：
  `POST /api/reader/me/passkeys/register/options` 先校验 `current_password`（以及
  TOTP/恢复码）；验证通过后返回 WebAuthn 注册选项（与管理员共用注册选项构造，要求
  `residentKey: "required"` 与 `userVerification: "required"`，确保凭据可发现并可用于
  免密登录），再经 `POST /api/reader/me/passkeys/register/verify` 保存凭据。
  `GET /api/reader/me/passkeys` 只列出自己的凭据；`DELETE /api/reader/me/passkeys/{id}`
  需要请求体 `{current_password}`（启用 TOTP 时另需 `code`），防止仅凭被盗会话修改验证
  因素。改密会清除该读者的 Passkey 与未完成 challenge。
- **Passkey 免密登录**（无需邮箱或密码）：`POST /api/reader/login/passkey/options`
  返回可发现凭据断言 challenge（不传 `allowCredentials`，`userVerification: "required"`）；
  浏览器 `navigator.credentials.get()` 后经 `POST /api/reader/login/passkey/verify`
  提交 `{challenge_id, credential}`，验证通过后直接签发 reader JWT 与 profile，
  `two_factor_required=false`。即使读者同时启用了 TOTP 或注册了第二因素 Passkey，
  该断言也直接完成登录：用户验证（PIN/生物识别）+ 私钥持有本身满足多因素要求，
  不会返回 `mfa_token`。前端在登录页的“登录”标签且浏览器支持 WebAuthn 时显示
  “使用 Passkey 登录”按钮，注册模式下不显示。
- **条件自动填充（Conditional UI）**：登录页挂载时检测
  `PublicKeyCredential.isConditionalMediationAvailable()`；支持时在“登录”标签把邮箱
  输入框的 `autocomplete` 升级为 `email webauthn`（注册标签恢复为 `email`），并通过
  同一套 `POST /api/reader/login/passkey/options` + `navigator.credentials.get({
  mediation: "conditional", signal })` 请求可发现凭据。用户从自动填充选择 Passkey 后
  直接验证并完成登录；未选择、取消或选择前失败保持静默。切换注册标签、提交密码、点击
  显式 Passkey 按钮或组件卸载都会 abort 挂起的 conditional 请求。
- **密码 + Passkey 第二因素登录**：`POST /api/reader/login` 在读者启用了 TOTP 或至少
  注册了一个 Passkey 时返回 `two_factor_required=true` 与短时效 `mfa_token`，并附带
  `totp_available` / `passkey_available` 告知前端可用方式：
    - TOTP / 恢复码：`POST /api/reader/login/2fa`（保持原契约，要求 TOTP 已启用）。
    - Passkey：`POST /api/reader/login/2fa/passkey/options`（body `{mfa_token}`）返回绑定
      该读者的断言 challenge（`allowCredentials` 仅含本人凭据），再经
      `POST /api/reader/login/2fa/passkey/verify` 提交 `{mfa_token, challenge_id,
      credential}` 换取 reader JWT 与 profile。
- `mfa_token` 仍然绑定 reader 受众、`token_version` 与短有效期；改密码/重置密码/停用账号
  后失效。只注册了 Passkey、未启用 TOTP 的读者会被要求完成 Passkey 第二因素，不能走
  TOTP 端点；两者都启用时任一方式均可完成登录。密码登录 + 第二因素流程与免密登录并存，
  删除所有 Passkey 后仍可用密码（无 TOTP 时单步）登录，不会锁死账号。
- 免密登录对未知凭据、已消费/过期 challenge、坏签名统一返回相同的 401
  （`Invalid or expired passkey login`），不暴露账号是否存在；若签名验证通过但账号已被
  停用，则返回 403 `Account deactivated` 且不签发 token。
- 删除账号会同步删除 `reader_passkey_credentials` 与 `reader_passkey_challenges`。

## 安全边界

- challenge 分别存于 `admin_passkey_challenges` / `reader_passkey_challenges` 表，5 分钟
  过期、一次性消费；消费发生在验证之前（失败尝试也会烧掉 challenge），并区分
  `register` / `authenticate` / `login_2fa` 用途与所属用户。
- 校验 RP ID / Origin / UP / UV / 签名与 sign count；sign count 回退会按库行为
  拒绝（防止克隆凭据重放）。读者第二因素的 `credential_id` 查询按 `reader_id` 限定，
  跨账号凭据无法通过验证；免密登录用 `credential_id` 解析唯一所有者并只在
  `authenticate` 用途的 challenge 上接受，和 `login_2fa` challenge 互不通用，所有验证
  失败返回同一个 401（停用账号除外）。
- Conditional UI 只是浏览器自动填充入口，仍走同一套可发现凭据断言、challenge 消费与
  RP/Origin/UV 校验；`AbortSignal` 只取消本地挂起的浏览器请求，不会放宽或复用服务器
  challenge，也不会暴露额外账号信息。
- 凭据表按管理员 `user_id` / 读者 `reader_id` 隔离；删除账号会同步清除对应凭据与
  challenge。
- 管理端登录接口使用 `RATE_LIMIT_AUTH`，注册/删除使用 `RATE_LIMIT_WRITE`；读者
  passkey 管理、免密登录与第二因素接口使用 `RATE_LIMIT_AUTH`。

## 配置

默认从 `SITE_URL` 推导 RP ID 与允许的 origin；`APP_ENV=development` 且站点域名
为 localhost 时额外接受本地 `:3000` / `:34567` 两个端口。生产部署确保
`SITE_URL` 是浏览器实际访问的 origin，或显式设置：

```bash
WEBAUTHN_RP_ID=blog.example.com
WEBAUTHN_ORIGIN=https://blog.example.com
WEBAUTHN_RP_NAME=X-Blog  # 可选，默认 SITE_TITLE
```

`WEBAUTHN_ORIGIN` 支持逗号分隔多个 origin（例如本地预览域名）。

## 验证

- 后端：`tests/auth/test_passkeys.py` 与 `tests/reader/test_reader_passkeys.py` 使用虚拟
  authenticator 覆盖注册、排除已有凭据、管理员与读者免密登录、replay/过期/origin 校验、
  跨账号隔离、challenge 用途隔离、停用账号拒绝、TOTP/Passkey 共存与删除账号清理。
- 前端：`tests/composables/usePasskeys.spec.ts`、
  `tests/composables/useReaderPasskeys.spec.ts`、`tests/composables/useReaderAuth.spec.ts`、
  `tests/api/reader/passkeys.spec.ts`、`tests/admin/passkey-login.spec.ts`、
  `tests/admin/security.spec.ts`、`tests/pages/login.spec.ts`、
  `tests/pages/account.spec.ts`；其中覆盖 conditional mediation 能力检测、
  `mediation`/`signal` 透传、输入框 autocomplete、取消/静默失败与显式操作 abort。
- E2E：`e2e/passkeys.spec.ts` 覆盖管理员 Passkey 注册 + 免密登录，以及读者 Passkey
  注册 + 免密登录 + 密码后的 Passkey 第二因素登录。
