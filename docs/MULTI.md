# 多人内核 v1 · 决策记录

基于 3.6.14。上游 README 的多人方案不是共享成员模型：`server` 和 `_runtime` 持有进程级服务；`bucket_manager` 以 vault 为权威；`dehydrator` 视角和摘要缓存、`tools/breath/{surface,feel,search}` 的今日与被动候选、关系、plan、`decay_engine`、`embedding_outbox`、`web` 的全库管理均没有逐成员边界。仅给 `domain` 赋值、切换目录或过滤末端文字不安全。`utils.load_config` 的非空环境覆盖 YAML；Web 设置可改进程环境，启动时另有 BOOT_ENV_CONFIG 快照。`hold` 可能依赖打标，`grow` 拆分要生成模型。多人模式不启动这些全局入口。

选择独立的 ombrebrain.multi 核心和单个无状态 MCP 地址。复用上游工具语义、检索评分和向量编码；SQLite 事务是唯一权威，免去 Markdown/向量双写与跨租户索引。访问路径：不可猜凭据 → 活跃身份和成员代次 → 单一会话 → 已授权行 → 关联与评分。共享事件只写一次。管理权限仅在本机数据库文件边界；没有全局管理员网络工具。无缓存、无自动打标或压缩。原单人运行时和 vault 不改变、不与多人进程共享数据。
## v1 边界与权限

`src/ombrebrain/multi/db.py` 的 SCHEMA 是可执行约束。内部 ID 为随机 128 位，与显示名分开。workspace → agent、person；room 属于一个 agent，非空 owner 按 (agent,owner) 唯一。member 表为加入代次，同房同人只有一个活跃代次。event 的 room、speaker、subject、source、形成时间、情绪和撤回状态分列；audience(event,member) 记录形成时有权在场的成员集合，不代表在线已读。room/seq、活动成员、凭据摘要、映射和任务 due 建索引。昵称不是身份。当前仅支持一个明确涉及对象，关联到更多人用独立关系事件；不推断画像。

|主体|能做|不能做|
|---|---|---|
|本机数据库所有者|CLI 建工作区、注册、成员、发证、撤销、备份、发布 Agent 偏好|没有 HTTP 管理令牌；禁止把数据库、CLI、shell 给不可信用户|
|本人单身份凭据|该私聊或该群本代次的记录；本人写入、纠正、归档、删除、导出|不能凭文本指定说话人、作用域、工作区或代他人改写|
|网关|仅在授权 Agent、平台、实例、外部账号和频道组合内换票|原始网关凭据不能直接调用 MCP；普通工具不能绑定新来源|
|共享事件|形成时成员中的当前有效代次可读；只存一份，作者操作影响全体|新人无旧历史，退出立即失权，重入为新代次，提及不授予权限|
|派生结果|双端都可读才显示关联；回顾、感受、承诺、关系在授权交集内实时算|没有跨域摘要、候选缓存、全局向量召回或按域回退|

`POST /mcp` 无状态 JSON-RPC Streamable HTTP，支持 2025-03-26、2025-06-18、2025-11-25 的 initialize / initialized / ping / tools/list / tools/call 子集。无 SSE、OAuth、浏览器 Origin、资源或批命令。Bearer 每请求重验；无效身份 HTTP 403；未知和不可见对象同一个 `isError`，不附带命中信息。成功结果在首个 text 块内为 JSON。参数见 `tools/list`；拒绝额外字段。只在本机或可信网络使用，另行部署需 TLS、限速和安全的密钥分发。服务 16 并发槽、短连接，SQLite 写事务串行；检索在授权集合内线性评分，返回至多 10 个。面向小型自托管，不承诺侧信道抵抗或高可用。

- `hold(content,kind?,subject?,feeling?)` 记录本人陈述的第一人称经历，可用 episode/promise/preference/reflection/relation；`read(id)` 显示在场权限快照。`breath` 时间衰减、未解承诺加权，`breath_search(query,mode?)` 支持 auto/literal。`today` 按 UTC，`relationships`、`feel`、`promises` 是原文视图，不生成情绪。`associate(id,other)` 与 `related(id)` 只建边和读双端，不复制内容。
- `export(before?)` 每页 20 个（用最后 id 继续），包含该会话可见原文及本人归档。`correct(id,content)` 替换正文并失效索引，不改形成时间；`archive(id)` 可恢复性隐藏，`archived` 仅本人查看。`forget(id)` 删除活库事件、边、向量和任务；不是抹除外部副本、源库、备份、客户端、已经发出的请求或存储介质快照。本人退出后由受信任管理员按留存规则处理，无历史自助访问。没有自动删除他人陈述的能力。
- `set_name(scope,value)`、`clear_name(scope)`：here 随成员代次；shared 只在本人私聊设/撤。`name(current?)` 当下要求 > 当前会话 > 明确共享 > guest，不返回来源，不改写历史。CLI `publish AGENT` 由标准输入设置该 Agent 公布的偏好，`agent_preference` 读取。

## 网关与撤销

延续 README 中的 shell 变量，服务在另一终端运行时执行。外部账号必须先由可信操作员独立核实；邀请证明通过本人控制的私有通道交付，这是第二个确认步骤。以下只用模拟身份。

```sh
bot=$(ob gateway "$a" network instance --out state/bot.key)
link=$(ob invite "$bot" "$x" account garden --room "$g" --out state/p.proof)
ob confirm state/x.key state/p.proof
ob via state/bot.key network instance account garden breath
ob unbind "$link"
ob revoke "$bot"
ob leave "$g" "$x"
ob revoke "$k"
```

私聊约定 channel=`direct` 且省略 `--room`。不同空间、Agent、平台、实例和频道分别邀请；不依赖外部 ID 跨群稳定性。邀请 600 秒一次性。`POST /v1/session` 带网关 Bearer，JSON 字段 `network,bot,account,channel` 来自已验签的原消息，不得取自引用、昵称或模型。返回 `access_token,expires_in`（60 秒），每份绑定最多 256 活票。`client.exchange` 每次独立建客户端。解绑、撤证、退群立即阻断后续请求；其余独立凭据仍独立有效。客户端必须另行隔离历史、工具和提示词；服务不能防止人或模型重新讲述已知内容。

退群时同一事务结束该成员代次的全部绑定（含待确认邀请），不影响私聊、其他群或其他成员。重入后可用原账号和频道重新邀请并确认；旧票与旧代次的历史权限不会恢复。

## 迁移、备份、回滚

停写后再操作。`ob backup old.db` 创建新文件；`ob --db checked.db restore old.db` 在不存在的新路径恢复并检查完整性；通过 `ob --db checked.db serve` 切回快照。恢复旧数据会恢复旧凭据及已删除记录，应先复核撤销、删除和绑定。`ob reindex` 仅重建当前 SQL 索引，不调用模型。

只给工具提供已人工审核的单人桶目录副本：顶层 Markdown 或 permanent/dynamic/feel/plans/archive 子树。`---` 头部只接受顶格、单行的 `id`（必填）、`created`、`archived`（true/false）和 `status`（archived/active）。值可用成对的单引号或双引号，行尾注释须用空白隔开，如 `archived: true # note`。`archive` 目录本身表示归档；各标记必须一致。未知字段、非法值、重复键或冲突会拒绝整批。无扩展 YAML、附件、信件、跨桶历史、旧向量和完整元数据迁移。先筛掉锁定或敏感文件。无时区按 UTC。保留原件。

```sh
ob migrate reviewed-buckets
ob migrate reviewed-buckets --backup before-quarantine.db
ob migrate reviewed-buckets --agent "$a" --person "$x"
ob migrate reviewed-buckets --agent "$a" --person "$x" --backup before-claim.db
ob migrate reviewed-buckets --agent "$a" --person "$x"
```

无 `--backup` 只预演（目标须已初始化）。未知归属仅登记摘要，正文留在源目录；认领须提供同一副本，仅进入指定私聊。按旧 ID 去重，新登记的 `v2:` 指纹同时校验文件文本和由头部、目录共同确定的归档状态。无归档标记的文件即使原文不变，移入或移出 `archive/` 也会改变状态。文本、归档状态或指定归属不符时，预演和写入均拒绝整批；写入事务回滚。核对 total=existing+inserted+unknown。不要将不同人的桶放在同一批。

旧版无版本指纹只记录文件文本摘要，无法证明登记时的归档状态。未认领的旧登记保持隔离，重扫和认领均拒绝，不根据当前路径补写指纹。可将该文件移出本批；若必须认领，先人工核对可信原始副本，再在登记前的备份副本中重新登记、认领。已导入的旧登记仅按原摘要和归属去重，匹配时计为 `existing`，不改写指纹或事件；遗忘后仍保留去重标记，不恢复事件。

## 可选向量

默认只检索原文。仅在独立、已获授权的环境中安装 `numpy`，服务与 `ob drain` 进程显式注入 `multi/.env.example` 中的 EMBED 变量和 `OMBRE_MULTI_ALLOW`（文件中每行一个事先审查过的 UTF-8 短文本 SHA-256 十六进制摘要，包括要允许的查询；不是内容清洗器）。不读取旧配置、.env 或其他模型凭据。仅精确匹配才可能发送原文；授权清单为实例级，务必只放可公开、无身份无秘密的内容。HTTPS base 后追加 `/embeddings`，不请求截断，校验批次顺序、长度、数值与模型/维度锁。不同模型请开新库。

授权清单每行须为 64 位小写十六进制摘要。查询和队列在发送前、使用结果或写入索引前重读清单；缺失、不可读或任一行无效时拒绝整份清单，检索退回原文。撤销不能收回已经发出的请求。

新增或修正的核准文本入持久去重队列，`ob drain` **手动**处理最多 100 个到期项（无定时任务），待尝试项上限 1000，退避且最多 4 次尝试，缺密钥不重试。第 4 次失败即移除任务，不删原文。已耗尽的旧任务或崩溃残留不占待尝试名额，在租期结束后的下次入队或处理时清除。按原授权根与成员代次在发送前、落盘前重新校验；不依赖短票长期有效。审查清单移除或权限撤销会跳过未完成作业。队列满、配置不符或未批准时原文仍保留，`queued:false`；检查原因后由本人重新确认。索引按事件保存，已授权读取才计算余弦；`mode:literal` 对照，`vector+literal` 联合路径，单条 `similarity` 且 `literal:false` 才是纯向量命中。没有生成、脱水、自动打标、跨域整理、旧面板或旧原始工具；非原实现全部工具的等价替代。
