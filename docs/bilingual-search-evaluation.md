# 双语混合检索可行性评估（2026-12-18）

结论：**技术上可行且有跨语言召回收益，但当前资源代价超出现有单机预算，不进入实现。**
保留黄金查询集与复现记录，等更小模型或更低 RSS 的加载方案出现后再评估。本文不引入任何
运行时依赖、模型文件或 schema 变更。

## 评估目标与约束

- 在现有 CJK/trgm 搜索之上评估本地 embedding + `pgvector`（开发环境 `sqlite-vec`）的
  可行性；先作为候选集混合排序，保留旧搜索兜底。
- 约束：Python 3.15、Oracle ARM64 单机（部署建议 4 GB 内存）、PostgreSQL 19、项目内不
  出现 Rust 源码（只能使用现成 Python 包/wheel，如 `model2vec-rs`）。

## 硬件与软件环境

- 主机：x86_64 Linux（AMD EPYC 7742，开发机；**不是** Oracle ARM64），Python `3.15.3`。
- 方案：`model2vec==0.13.0`（`model2vec-rs==0.6.1`、`tokenizers==0.23.3`、
  `numpy==2.5.5`、`safetensors==0.8.0`）+ `sqlite-vec==0.1.9`。
- 模型：`minishlab/potion-multilingual-128M`（MIT，ModelScope 镜像，`model.safetensors`
  SHA-256 `14b5eb39cb4ce5666da8ad1f3dc6be4346e9b2d601c073302fa0a31bf7943397`，与
  ModelScope 文件 API 一致）。HuggingFace 直连在当前环境超时；获取模型需依赖可用镜像或
  把模型固化进构建/部署缓存。
- 未选 `fastembed`/`onnxruntime`：PyPI 最新 `onnxruntime 1.32.0` 只发布到 `cp314` 的
  Linux wheel（含 aarch64），没有 Python 3.15 wheel；`sentence-transformers`/PyTorch
  体积与内存更不适合该单机预算。

## 语料、切块与黄金查询集

- 语料：仓库 `docs/` 下 26 个 Markdown 文档（排除体积很大的 `CHANGELOG*.md`），共
  199 个切块（按段落约 1200 字符切块、150 字符重叠，并加文档标题前缀）。
- 现有词法基线：复刻 SQLite 路径的 AND 子串匹配（每个空白分词必须出现在 title/content
  中），按文档倒序取前 5。
- Embedding 检索：`StaticModel.encode` 生成 256 维向量，`vec0` KNN 取 40 个 chunk，
  按 chunk 命中顺序去重得到前 5 篇文档。
- 混合排序：词法前 10 与语义前 10 做 RRF（`k=60`）取前 5。
- 黄金查询集（20 条：8 条 zh→en、7 条 en→zh、5 条同语言；目标为单篇文档）：

| 子集   | 查询                                       | 目标文档                             | 词法名次 | int8 语义名次 | RRF 名次 |
| ------ | ------------------------------------------ | ------------------------------------ | -------- | ------------- | -------- |
| zh→en  | 备份恢复 灾难                              | `docs/backup.md`                     | —        | 1             | 1        |
| zh→en  | 断链 缺失元数据                            | `docs/content-health.md`             | —        | 15            | —        |
| zh→en  | 响应式图片 压缩                            | `docs/media-derivatives.md`          | —        | 11            | —        |
| zh→en  | 翻译健康 语言切换                          | `docs/translations.md`               | —        | 1             | 1        |
| zh→en  | 本地流水线 依赖扫描                        | `docs/ci.md`                         | —        | 10            | 10       |
| zh→en  | 性质测试 不变量                            | `docs/verification.md`               | —        | 2             | 2        |
| zh→en  | 版本发布 更新日志                          | `docs/RELEASING.md`                  | —        | 1             | 1        |
| zh→en  | 中文搜索 二元组索引                        | `docs/search-router-integration.md`  | —        | 8             | 8        |
| en→zh  | experiments technology roadmap bets        | `docs/roadmap.md`                    | —        | 7             | 7        |
| en→zh  | external mentions moderation queue         | `docs/webmentions.md`                | —        | —             | —        |
| en→zh  | fingerprint security key login             | `docs/passkeys.md`                   | —        | 3             | 3        |
| en→zh  | free cloud virtual machine deployment      | `docs/deployment-oracle.md`          | —        | 2             | 2        |
| en→zh  | content security policy headers            | `docs/security.md`                   | —        | 8             | 9        |
| en→zh  | feature flags validation                   | `docs/experiments.md`                | —        | —             | —        |
| en→zh  | read only tools language model             | `docs/agent-surface.md`              | —        | 12            | —        |
| same-en| markdown export frontmatter                | `docs/markdown-frontmatter.md`       | 2        | 1             | 1        |
| same-en| FastAPI Nuxt PostgreSQL                    | `docs/architecture.md`               | 6        | 3             | 4        |
| same-zh| Webmention 审核队列                        | `docs/webmentions.md`                | 1        | 1             | 1        |
| same-zh| 路线图 双语 检索                           | `docs/roadmap.md`                    | 1        | 1             | 1        |
| same-zh| Docker Compose 限流                        | `docs/deployment.md`                 | 1        | 1             | 1        |

## 检索质量（top-5 召回 / top-1 / MRR）

| 方案                 | 全部 R@5 | 全部 top-1 | 全部 MRR | zh→en R@5 | en→zh R@5 | 同语言 R@5 |
| -------------------- | -------- | ---------- | -------- | --------- | --------- | ---------- |
| 现有词法基线         | 0.20     | 0.15       | 0.183    | 0.00      | 0.00      | 0.80       |
| embedding float32    | 0.60     | 0.35       | 0.479    | 0.50      | 0.429     | 1.00       |
| RRF 混合（float32）  | 0.55     | 0.35       | 0.466    | 0.50      | 0.286     | 1.00       |
| embedding int8       | 0.55     | 0.35       | 0.470    | 0.50      | 0.286     | 1.00       |
| RRF 混合（int8）     | 0.55     | 0.35       | 0.453    | 0.50      | 0.286     | 1.00       |

观察：

- 跨语言查询从 0 召回提升到 R@5 0.29–0.50；同语言查询由 0.80 升至 1.00。
- 简单 RRF 没有超过纯语义召回：词法在跨语言子集没有贡献，同语言命中还会挤占语义前 5；
  若未来实现，候选集应以语义为底、词法作为精确命中加分或仅作 embedding 不可用时的兜底。
- 静态模型仍有明显漏检（`external mentions moderation queue` 和
  `feature flags validation` 未进 top-10），小语料（26 篇）与作者自拟查询也不足以替代
  真实搜索日志；需要线上/更大语料复测。

## 资源与延迟

| 指标                         | float32 模型     | int8 量化模型保存到磁盘                |
| ---------------------------- | ---------------- | -------------------------------------- |
| 模型目录大小                 | 531.0 MB         | 146.7 MB（`model.safetensors` 123 MB） |
| 加载耗时                     | 4.44 s           | 4.34 s                                 |
| 199 chunks 批量生成          | 30.5 ms          | 21.3 ms                                |
| 加载后 RSS                   | 1,707 MB         | 1,341 MB                               |
| 生成全部 chunk 后 RSS        | 1,805 MB         | 1,433 MB                               |
| 单条查询编码 p50 / p95       | 0.027 / 0.032 ms | 0.028 / 0.035 ms                       |
| `sqlite-vec` KNN p95         | 0.306 ms         | 0.309 ms                               |
| 编码 + KNN 合计 p95          | 0.336 ms         | 0.342 ms                               |
| 词法基线查询 p95（内存语料） | 1.242 ms         | —                                      |

测量方式：查询延迟为 20 条查询 × 30 轮共 600 次样本，warm 后取 p95；RSS 读
`/proc/self/status` 的 `VmRSS`。注意 KNN 只有 199×256 向量，生产 `pgvector` 的 HNSW
延迟未在本环境测到。

**主要阻力是常驻内存与镜像体积**：即使用 int8 把磁盘模型从 531 MB 压到 147 MB，worker
加载后仍常驻约 1.4 GB（tokenizer/rust 后端占大头）；在建议的 4 GB Oracle 实例上，
worker 单独占约 35% 内存，且镜像/启动新增 4 秒级耗时。这个量级超出现有单机轻量 worker
的预算，不能按“顺手加一个检索”上线。

## ARM64 / PG19 / 依赖核验

- Python 3.15 + Linux aarch64 的 wheel 解析已通过 `uv pip install --dry-run --python 3.15
  --python-platform aarch64-unknown-linux-gnu --only-binary :all:`：
  `model2vec-rs-0.6.1-cp310-abi3-manylinux_2_28_aarch64.whl`、
  `tokenizers-0.23.3-cp310-abi3-manylinux_2_17_aarch64.whl`、
  `numpy-2.5.5-cp315-...-aarch64.whl`、`safetensors-0.8.0-cp310-abi3-manylinux...aarch64.whl`、
  `sqlite_vec-0.1.9-py3-none-manylinux_2_17_aarch64.whl` 均存在。`model2vec-rs` 是预编译
  Python 依赖 wheel，不向仓库引入 Rust 源码；`model2vec` 与模型均为 MIT。
- 开发环境 `sqlite-vec 0.1.9` 在 Python 3.15 下已实际加载并执行 KNN。
- `pgvector`：Docker Hub 已有 `pgvector/pgvector:1.0.0-pg19-trixie`（以及
  `0.8.7-pg19-*`、`pg19` 等）镜像，amd64/arm64 均有（镜像元数据约 174 MB/架构）；但本
  环境没有可用 Docker daemon（`podman` 存储驱动冲突），**未实际拉起 PostgreSQL 19 +
  pgvector 做性能/迁移验证**。当前 compose 用 `postgres:19-alpine`，采用需改为
  pgvector 镜像或自建 Alpine 扩展包，并新增 `CREATE EXTENSION vector` 迁移。

## 决策与后续

按路线图退出条件“延迟/内存超预算时不推进”，本次**不把依赖、模型、迁移或混合检索代码
合入仓库**，也不改变默认搜索路径；保留本黄金查询集作为未来复测基线。若以后重新打开：

1. 找到更小的多语言静态模型，或降低 tokenizer/加载峰值，使 worker 常驻 RSS 回到可控范围
   （建议目标 ≤ 512 MB），并记录同口径的模型/镜像体积。
2. 在真实 ARM64 机器上复测加载/编码延迟与 RSS，并实际运行 PostgreSQL 19 + pgvector
   验证扩展与 HNSW 索引。
3. 在真实搜索日志或更大的双语文档集上复测词法 vs 语义 vs 混合（避免小语料过拟合），
   确认跨语言收益能覆盖新数据库镜像与 worker 资源成本后再决定是否做默认关闭的试点。
