# Oracle Cloud Always Free 部署指南（ARM64）

本文把仓库里的 Docker Compose 栈部署到 Oracle Cloud 的 Always Free
Ampere A1 实例上，目标成本为 $0。命令以 Ubuntu 24.04（aarch64）和
`/opt/x-blog` 为准，与 `.github/workflows/deploy.yml` 的路径一致。

> 成本前提：Always Free 额度为 **2 OCPU / 12 GB 内存**、200 GB 块存储、
> 10 TB/月出站流量；需要信用卡或可当信用卡用的借记卡做身份验证。
> 超出额度或升级为按量付费会产生费用。

## 1. 创建实例

1. 在 OCI 控制台创建 Compute Instance：
    - Shape：`VM.Standard.A1.Flex`，建议 **2 OCPU / 4 GB**（内存不够再扩到
      8–12 GB；总配额 12 GB）。
    - Image：Ubuntu 24.04（aarch64）。
    - Boot volume：50–100 GB 即可。
    - 分配公网 IPv4，使用你的 SSH 公钥。
2. VCN 安全列表入站规则：
    - TCP 22，仅你的出口 IP。
    - TCP 80、443，`0.0.0.0/0` 与 `::/0`。
    - 出站保持默认全放行。
3. 遇到 `Out of host capacity`：换可用性域、换区域或过一段时间重试；
   这是 Always Free A1 的常见限制，不是配置错误。

实例创建后：

```bash
ssh ubuntu@<公网 IP>
sudo apt-get update && sudo apt-get upgrade -y
```

## 2. 安装 Docker 与 Caddy

```bash
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io \
  docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker "$USER"
newgrp docker
```

限制 Docker 日志，避免长期运行写满磁盘：

```bash
sudo tee /etc/docker/daemon.json >/dev/null <<'JSON'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
JSON
sudo systemctl restart docker
```

安装 Caddy（官方 apt 源）：

```bash
sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
  | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
  | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt-get update
sudo apt-get install -y caddy
```

## 3. DNS 与 TLS

1. 在 DNS 服务商添加 `A` 记录：`blog.example.com -> <公网 IP>`。
2. 如果使用 Cloudflare：先把记录设为 **DNS only（灰云）**，让 Caddy 用
   HTTP-01 申请证书。橙云代理会挡住 ACME 的 HTTP 验证；要保留代理，
   需要改成 DNS-01 或使用 Cloudflare Origin Certificate，本文不展开。

> 已安装 Cloudflare `cf` CLI 时，可登录后创建记录（先用 `--dry-run` 校验，
> `proxied: false` 保持灰云）：
>
> ```bash
> cf auth login
> cf dns records create --zone example.com --dry-run \
>   --body '{"type":"A","name":"blog","content":"<公网 IP>","proxied":false,"ttl":1}'
> ```
>
> 确认输出后去掉 `--dry-run` 再执行。

如果启用了 `ufw`，先放行端口：

```bash
sudo ufw allow 80,443/tcp
```

Caddy 的站点配置与证书检查在下一节 clone 完成后进行。

## 4. 获取代码与配置

```bash
sudo mkdir -p /opt/x-blog
sudo chown "$USER":"$USER" /opt/x-blog
git clone https://github.com/pplmx/x-blog.git /opt/x-blog
cd /opt/x-blog
```

创建 `.env`（仅被 Docker Compose 读取，不会自动挂进容器）：

```bash
cat > .env <<EOF
POSTGRES_PASSWORD=$(openssl rand -hex 24)
JWT_SECRET_KEY=$(openssl rand -hex 32)
SITE_URL=https://blog.example.com
NUXT_PUBLIC_SITE_URL=https://blog.example.com
SITE_TITLE=X-Blog
SITE_LANGUAGE=zh-CN
METRICS_TOKEN=$(openssl rand -hex 24)
EOF
chmod 600 .env
```

注意：

- `SITE_URL` 与 `NUXT_PUBLIC_SITE_URL` 必须使用同一个 origin。前者生成
  RSS/Atom、sitemap 和邮件里的绝对链接，后者生成页面 OG/JSON-LD。
- 可选项按需追加到 `.env`：`SMTP_*`（密码重置、访客 Newsletter、回复邮件）
  与 `VAPID_*`（Web Push）。生成/配置方式见
  [deployment.md 的“环境配置”与“Redis / Valkey 与邮件（可选）”](./deployment.md)。
- `METRICS_TOKEN` 不设置时 `/metrics` 返回 404；设置后抓取需要
  `Authorization: Bearer <token>`。

Caddy 配置就绪后复制站点副本并重载：

```bash
sudo cp /opt/x-blog/infra/caddy/Caddyfile /etc/caddy/Caddyfile
sudo sed -i 's/ops@example.com/you@example.com/' /etc/caddy/Caddyfile
sudo sed -i 's/x-blog.example.com/blog.example.com/' /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

`/etc/caddy/Caddyfile` 是站点自己的副本，不随仓库部署覆盖。仓库里的
Caddyfile 更新后，手动对比并合并：

```bash
sudo diff -u /etc/caddy/Caddyfile /opt/x-blog/infra/caddy/Caddyfile
```

确认 Caddy 监听 80/443、证书签发成功：

```bash
sudo systemctl status caddy --no-pager
sudo journalctl -u caddy -n 50 --no-pager
ss -ltnp | grep -E ':80|:443'
```

## 5. 首次启动与管理员

推荐让 GitHub Actions 构建并部署镜像（见下一节），因为 ARM64 构建在 CI
里完成，不占用实例 CPU。若要先在本机验证，可以直接构建（4 GB 实例上
Nuxt 构建可能吃紧，8 GB 更稳）：

```bash
cd /opt/x-blog
docker compose build
docker compose up -d --wait
```

首次启动会：

1. 启动 compose 中定义的 PostgreSQL 与 Valkey；
2. 后端执行 `alembic upgrade head`（含 `pg_trgm` 扩展与 GIN 索引）；
3. 启动 backend、worker、frontend。

创建初始管理员（只在首次需要）：

```bash
read -rsp 'Admin password: ' ADMIN_PASSWORD; echo
docker compose exec -e ADMIN_PASSWORD="$ADMIN_PASSWORD" backend \
  python -m app.init_admin
unset ADMIN_PASSWORD
```

登录 `/admin` 后立即修改密码。`ADMIN_PASSWORD` 只用于这条命令，不需要
写进 `.env`。

上传文件与头像分别存放在后端容器的 `uploads`、`avatars` 命名卷中（挂载到
`/app/static/uploads`、`/app/static/avatars`），Caddy 把 `/static/uploads/*`
反向代理给后端，因此不需要在宿主机准备上传目录。备份与恢复必须同时覆盖这两个卷。

## 6. GitHub Actions 手动部署

> 持续部署（CD）已暂停：向 `main` 推送提交或发布 release tag 都不会自动
> 部署，发布本身也不部署。下面的部署只能在配置好服务器和 secrets 后显式
> 手动触发。

部署前必须在 GitHub 仓库配置全部必需的 Actions secrets；缺少任意一项时，
`Deploy` 的 `preflight` job 会在构建前直接失败：

| Secret               | 值                                                        |
| -------------------- | --------------------------------------------------------- |
| `SERVER_HOST`        | 实例公网 IP                                               |
| `SERVER_USER`        | `ubuntu`                                                  |
| `SSH_KEY`            | 部署用的 SSH 私钥（公钥在 `ubuntu` 的 `authorized_keys`） |
| `SERVER_KNOWN_HOSTS` | `ssh-keyscan -H <公网 IP>` 的输出，先核对主机指纹         |

然后在 `production` environment 上限制为 `main` 分支（可选加 required
reviewers）。`main` 的保护规则：外部 PR 必须 Test 全绿；维护者可直接
push（本地 pre-push 会跑 `just ci`）。禁止 merge commit，只允许 rebase 或
squash，保持线性历史。

`Deploy` 工作流只支持手动 `workflow_dispatch`。从 `main` 手动触发；它会
部署所触发的 commit（若该 commit 已不是 `origin/main`，远端脚本会跳过）：

```bash
gh workflow run deploy.yml --ref main
gh run list --workflow=deploy.yml --limit 3
gh run watch <run-id>
```

也可以在 GitHub Actions 页面选择 `Deploy` → `Run workflow`，分支选 `main`。

`Deploy` 会：

1. 在 GitHub 的 arm64 runner 上原生构建并推送 `linux/arm64` 镜像到 GHCR；
2. SSH 到 `/opt/x-blog`，`git fetch origin main` 并拒绝部署过期 commit；
3. `docker compose pull backend frontend`，`up -d --wait`；
4. 预热搜索缓存。

部署完成后检查：

```bash
cd /opt/x-blog
docker compose ps
curl -fsS https://blog.example.com/health
curl -fsS https://blog.example.com/sitemap.xml | head
docker compose logs --since=10m backend worker frontend
```

`/health` 返回的 `version` 应与当前 release 一致。

## 7. 备份与恢复

Always Free 实例可能因长期低负载被回收，备份不是可选项。

仓库提供崩溃安全的备份/恢复脚本（临时目录写入、校验归档、`flock` 防止重叠、
按文件名清理 14 天前产物、每份备份独立的 `SHA256SUMS-<日期>` 校验和）。
备份脚本使用 postgres 容器内的 `pg_restore --list` 验证 dump，恢复脚本同样在容器内
执行 `pg_restore --clean --if-exists --single-transaction`，因此宿主机无需安装
`postgresql-client`：

```bash
sudo install -m 700 infra/backup.sh /usr/local/bin/xblog-backup.sh
sudo install -m 700 infra/restore.sh /usr/local/bin/xblog-restore.sh
```

`/etc/systemd/system/xblog-backup.service`：

```ini
[Unit]
Description=X-Blog backup

[Service]
Type=oneshot
ExecStart=/usr/local/bin/xblog-backup.sh
```

`/etc/systemd/system/xblog-backup.timer`：

```ini
[Unit]
Description=Daily X-Blog backup

[Timer]
OnCalendar=*-*-* 04:15:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now xblog-backup.timer
```

把备份复制到实例之外（OCI Object Storage Always Free 有 20 GB，可用
S3 兼容接口 + `rclone`，或 `oci os object put`）。`.env` 也要单独保存到
密码管理器或离线备份，否则重建时数据库密码与 JWT 密钥会丢失。

至少每月做一次恢复演练。脚本只校验目标日期的 `SHA256SUMS-<日期>`，停止
`frontend/backend/worker`，在单个事务中恢复数据库并用一次性后端容器解压静态文件，
随后重新启动服务并等待 `/health/ready` 通过（恢复脚本会轮询最多 60 秒，失败则退出非零）：

```bash
cd /opt/x-blog
sudo /usr/local/bin/xblog-restore.sh YYYY-MM-DD
```

每份备份的 `db-<日期>.dump`、`static-<日期>.tar.gz` 与 `SHA256SUMS-<日期>` 需一起
保留；只保留旧 dump 而没有对应校验和文件的备份会被恢复脚本拒绝。

## 8. 闲置回收与日常运维

Oracle 官方会回收闲置的 Always Free 实例：7 天内 CPU、网络、内存的
95 分位都低于 20% 时可能被判定闲置。低流量博客有被命中的可能。应对方式：

- 保持异机备份和可重建的部署脚本；
- 定期检查实例状态与磁盘；
- 如果实例被回收，按本文重建并恢复备份即可；
- 需要更稳的保障时升级为按量付费（Always Free 额度内仍不收费，但需自行
  确认计费规则）。

日常检查：

```bash
cd /opt/x-blog
docker compose ps
docker compose logs --since=1h backend worker
df -h
```

## 9. 故障排查

| 现象                                   | 处理                                                                     |
| -------------------------------------- | ------------------------------------------------------------------------ |
| `Out of host capacity`                 | 换可用性域/区域，或稍后重试                                              |
| `no matching manifest for linux/arm64` | 镜像不是 arm64 构建；重新运行 `Deploy`                                   |
| `Deploy` 在 `preflight` 快速失败       | 必需的 Actions secrets 未配齐（日志会列出缺失项）                        |
| Caddy 申请证书失败                     | DNS 未生效、Cloudflare 橙云代理、80/443 未放行                           |
| 502 Bad Gateway                        | `docker compose ps` 看容器是否健康；看 backend/frontend 日志             |
| `/static/uploads/...` 404              | 确认 Caddy 使用仓库当前版本的反代规则，且后端已挂载 `/static`            |
| `/healthz` 无响应                      | 查看 frontend 日志；该探针只检查 Nitro 存活，不访问后端数据库            |
| worker unhealthy                       | `docker compose logs worker`；确认 PostgreSQL 正常、Procrastinate 表已建 |
| 迁移失败（`pg_trgm` 权限）             | compose 内的 `xblog` 是超级用户；外部 PostgreSQL 需授予建扩展权限        |
