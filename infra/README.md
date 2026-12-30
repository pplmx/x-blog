# infra/

部署侧、不会被工具按路径自动发现的文件。被工具发现的位置留在原处，见文末。

## 内容

- `caddy/Caddyfile`：宿主机反向代理（TLS/ACME、静态上传缓存、统一安全头、代理到后端/前端）。`/metrics` 默认仅允许回环，远程抓取需加入 Prometheus 来源 IP；全局 body/response 超时放宽到 5m 以容纳 130 MiB 媒体归档恢复和大 CSV/ZIP 导出；`/preview*` 单独使用 `Referrer-Policy: no-referrer`。

- `prometheus/prometheus.yml`：外部 Prometheus 抓取示例（Bearer token 文件 + 绝对路径 `rule_files`）。
  按以下布局安装到 `/etc/prometheus/`：

  ```text
  /etc/prometheus/prometheus.yml          <- infra/prometheus/prometheus.yml
  /etc/prometheus/xblog-alerts.yml        <- infra/prometheus/xblog-alerts.yml
  /etc/prometheus/xblog-metrics-token     <- 手写 token，属主 prometheus，权限 600
  ```

  安装 token 文件时确保运行 Prometheus 的用户可读（Debian/Ubuntu 包默认用户为
  `prometheus`）：

  ```bash
  sudo install -o prometheus -g prometheus -m 600 /dev/null /etc/prometheus/xblog-metrics-token
  printf '%s' 'YOUR_METRICS_TOKEN' | sudo tee /etc/prometheus/xblog-metrics-token >/dev/null
  ```

  启动 `/etc/prometheus/prometheus.yml` 后即可通过回环 `127.0.0.1:18888/metrics`
  抓取（Caddy 仅放行回环来源）。

- `prometheus/xblog-alerts.yml`：队列/worker、抓取中断、缓存错误、延迟、搜索路由、Web Vitals 告警规则（含 scheduled-post 指标采集失败告警）。

- `grafana/xblog-dashboard.json`：可导入的 Grafana 仪表盘（使用 Prometheus 数据源；Grafana 不在 compose 内）。

- `caddy/check_routes.py`：`just caddy-check` 与 CI 共用的 Caddy 路由优先级/安全头断言（读取 `caddy adapt` 的 JSON）。

- `backup.sh` / `restore.sh`：崩溃安全的数据库+静态文件备份与恢复演练脚本（部署到服务器 `/usr/local/bin/`）。每次备份写入独立的 `SHA256SUMS-<日期>`，恢复只校验目标日期；dump 校验与恢复均使用 postgres 容器内的 `pg_restore`，恢复数据库使用 `--clean --if-exists --single-transaction`，宿主机无需安装 `postgresql-client`。

远端部署脚本内联在 `.github/workflows/deploy.yml`，只有一个消费者，无需拆出文件。

## 部署流程

1. `test.yml` 在推送时运行全部门槛。
2. 自动部署已暂停；`deploy.yml` 仅通过 `workflow_dispatch` 手动触发（通常从 `main`），在 GitHub arm64 runner 构建并推送镜像到 GHCR，再 SSH 到服务器按 digest 拉取并启动。
3. 服务器上的内联脚本在 `/opt/x-blog` 校验目标 SHA 与 `main` 一致（提交过期则失败），detached checkout 后执行 `docker compose up -d --wait`；健康检查失败时回滚上一组镜像。目标主机与所需 secrets 见 [docs/deployment-oracle.md](../docs/deployment-oracle.md)。

## 检查

```bash
just caddy-check
```

## 刻意不放在这里

路径即契约，移动会破坏工具发现：

- `.github/workflows/`、`justfile`、`docker-compose.yml`
- `backend/nova/Dockerfile`、`frontend/aura/Dockerfile` 及各自 `.dockerignore`
- `ruff.toml`、`pytest.toml`、`ty.toml`、`.coveragerc.toml`
- `.pre-commit-config.yaml`、`.rumdl.toml`

新的运维脚本（备份、证书、健康检查）放在 `infra/`，不要放进包目录。
