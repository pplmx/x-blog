# Admin passkeys（WebAuthn）

管理员可以使用 Passkey 免密码登录后台，同时保留密码 + TOTP / 恢复码作为回退路径。实现位置：`app/services/passkeys.py`、`app/routers/admin_passkeys.py`、`frontend/aura/app/pages/admin/login.vue`、`frontend/aura/app/pages/admin/security.vue`。

## 流程与契约

- **注册**（需已登录管理员）：`POST /api/admin/passkeys/register/options` → 浏览器
  `navigator.credentials.create()` → `POST /api/admin/passkeys/register/verify`。
  凭据必须是可发现（resident/discoverable）密钥，且要求
  `userVerification: "required"`，因此后续可以无用户名登录。
- **登录**（无需密码）：`POST /api/admin/passkeys/login/options` → 浏览器
  `navigator.credentials.get()` → `POST /api/admin/passkeys/login/verify`。
  验证成功后签发与密码登录相同的 admin JWT；启用 2FA 的账号用 Passkey 登录时
  Passkey 的用户验证 + 私钥持有即构成多因素认证。
- **管理**：`GET /api/admin/passkeys` 只列出当前管理员的凭据；`DELETE
  /api/admin/passkeys/{id}` 只能删除自己的凭据；注册和删除写入审计日志
  （`admin_passkey.register` / `admin_passkey.delete`）。
- 密码 + TOTP 流程不变，删除所有 Passkey 也不会锁死后台。

## 安全边界

- challenge 存于 `admin_passkey_challenges` 表，5 分钟过期、一次性消费；消费
  发生在验证之前（失败尝试也会烧掉 challenge），并区分 `register` /
  `authenticate` 用途与所属管理员。
- 校验 RP ID / Origin / UP / UV / 签名与 sign count；sign count 回退会按库行为
  拒绝（防止克隆凭据重放）。
- 凭据表按管理员 `user_id` 隔离；删除管理员账号会同步清除其凭据与 challenge。
- 登录接口使用 `RATE_LIMIT_AUTH`，注册/删除使用 `RATE_LIMIT_WRITE`。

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

- 后端：`tests/test_passkeys.py` 使用虚拟 authenticator 覆盖注册、排除已有
  凭据、登录、replay/过期/origin 校验、跨管理员隔离和删除账号清理。
- 前端：`tests/composables/usePasskeys.spec.ts`、
  `tests/admin/passkey-login.spec.ts`、`tests/admin/security.spec.ts`。
