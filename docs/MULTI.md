# 多人内核 v1 · 决策记录

基于 3.6.14。上游 README 的多人方案不是共享成员模型：`server` 和 `_runtime` 持有进程级服务；`bucket_manager` 以 vault 为权威；`dehydrator` 视角和摘要缓存、`tools/breath/{surface,feel,search}` 的今日与被动候选、关系、plan、`decay_engine`、`embedding_outbox`、`web` 的全库管理均没有逐成员边界。仅给 `domain` 赋值、切换目录或过滤末端文字不安全。`utils.load_config` 的非空环境覆盖 YAML；Web 设置可改进程环境，启动时另有 BOOT_ENV_CONFIG 快照。`hold` 可能依赖打标，`grow` 拆分要生成模型。多人模式不启动这些全局入口。

选择独立的 ombrebrain.multi 核心和单个无状态 MCP 地址。复用上游工具语义、检索评分和向量编码；SQLite 事务是唯一权威，免去 Markdown/向量双写与跨租户索引。访问路径：不可猜凭据 → 活跃身份和成员代次 → 单一会话 → 已授权行 → 关联与评分。共享事件只写一次。管理权限仅在本机数据库文件边界；没有全局管理员网络工具。无缓存、无自动打标或压缩。原单人运行时和 vault 不改变、不与多人进程共享数据。
