# review-finding-conversations 决策记录

日期：2026-08-16
适用分支：spec/review-finding-conversations（从 project/main 新建）

这份文档记录 design.md / requirements.md 里看不到的东西：为什么这么定、推翻过什么、核实过什么。目的是让下一个会话不用重新推导，也不要重新踩坑。

## 1. 定调（经过多轮修正才定下来）

- 这是 **UI / UX 改进**计划，不是领域建模、不是权限工程。
- **审批与否是管理员的人类判断。** 系统不需要用机器约束保护这个判断。第一版 design 曾把「门禁不得读消息」抬成核心不变式，配了属性测试、安全章节、12 条 Correctness Properties——已全部删除。消息不接线到 `can_approve` / `is_resolved` 是默认行为，什么都不做即可。
- **插件开发者是用户，不是 Market 的内部开发者。** 要清掉的是 Market 内部模型词（snapshot / evidence / structured / next_actor / disposition）；`commit` / `SHA` / `GitHub` / `Actions` / `Release` 必须保留，那是他们的日常词。
- 不要过度设计。第一版 design 约 700 行，砍到 192 行后才对。

## 2. 领域模型：选了懒建链接表，否决了加非空列

**已否决方案**：在 `plugin_review_comments` 上加 `conversation_id`，非空，finding 创建时同事务建会话。

否决理由：它需要全量回填迁移、`ondelete=RESTRICT` + `single_parent` 的级联推理，并且**违背了仓库自己的先例**。`app/models/conversation.py` 里两个既有 surface（`SubmissionReviewConversation`、`PluginCommentThread`）都是懒建链接表，`ConversationSurfaceService._submission_link()` / `_plugin_link()` 就是懒建实现。原方案给懒建列出的两条反对理由（并发竞态、前端拿不到 thread id）在这两个已上线 surface 上都不成立。

**采用方案**：新增 `review_finding_conversations` 链接表，照抄 `SubmissionReviewConversation`。迁移缩成「一张表 + 一个 enum 值」，downgrade 就是 drop table。既有 finding 就是「还没有线程」。

配套决策：

- **不新建 service 类。** 在既有 `ConversationSurfaceService` 上加 `finding_thread()` / `add_finding_message()` / `_finding_link()`。
- **可写规则直接复用** `_WRITABLE_SUBMISSION_STATUSES = {SUBMITTED, IN_REVIEW}`，不发明「且 case 为 open」的第二条规则。两个通道同一条规则。
- `can_moderate=False`，与投稿级审核沟通一致。
- `ConversationMessage` 零新增列——这是「组合不合并」的验收面。

## 3. 被推翻的论断

**「领域决策 gate 住布局」——我自己推翻了。**

原论证：右栏承载线程后变主从结构，360px 装不下，所以三栏布局必须先重写。

推翻理由：那个前提只在「线程必须活在右栏」时成立。改成审核员侧点开 **Sheet**（宽 `sm:max-w-[520px]`）之后，三栏布局一行不改，断点工作与本 spec 解耦，可以和左侧栏折叠一起走独立 PR。

**Phase 2（完整路由化 / 主题迁移 / 移动端导航）——抬高后收回。**

- 完整路由页：实质收益只有分享链接和后退键。通知深链用现有 `?submission=` 加两个参数就能解决。
- 主题 hex 迁移：浅色模式今天靠 `index.css` 里 `.light [class~="bg-[#10101b]"]` 属性选择器补丁能正常工作，对开发者体验**零增益**，属可维护性风险，不该混进 UX 计划。
- 移动端导航：开发者不会在手机上修插件投稿。

**「诊断指引需要改写成告诉开发者该做什么」——错的。**

读了 `zh-CN/review.json` 才发现那 16 条已经是这么写的（「这是 Market 的处理异常，不代表插件代码有问题」「验证状态异常时无需盲目修改代码」「下一步：作者查看日志并修复」+ 3 步具体步骤）。改动 7 的真实价值是**统一用词与修碎片拼接**，不是重写语气。不要动那些指引的表述意图。

## 4. 通知覆盖调查（这是排序翻转的原因）

读了 `review_notification_service.py` / `notification_service.py` / `submission_review_service.py`，查出三个洞：

**洞一：系统把责任方切给作者，却不通知他。**
`_review_progress` 里 `if counts.unresolved > 0: next_actor="author"`，`unresolved` 统计所有严重程度；而 `add_comment` 只在 `severity in {CRITICAL, MAJOR}` 时发通知。一条 `minor` 意见就能让队列显示「等待作者」、作者侧显示「轮到你处理」，而作者收不到任何提示。`update_comment` 完全没有通知调用。

**洞二：审核员主动关闭是静默的。**
`_close_case` 传 `ReviewDecision.CANCELED`，而 `concluded` 只处理 `APPROVED` / `REJECTED`，其余 `else: return`。

**洞三（结构性）：只有站内通知。**
`NotificationService` docstring 即「站内通知服务。」，只往 `notifications` 表写行。无邮件、无 webhook、无推送。作者必须主动回站点铃铛。`_notify_author` 的 `target_url` 恒为 `/my/plugins?submission={id}`，而 `MyPlugins` 自动打开时固定 `setSection("overview")`，所以通知永远落在概览页。

**结论：排序翻转。** finding 对话从第一位挪到第四位；最前面变成补通知（改动 8+9），第二位是等待可见性——因为在只有站内通知的前提下，作者回站那一眼是他唯一的信息来源。

**邮件：用户明确要求放到最后考虑，本计划不含。** 但它是洞三的唯一真正解法。

## 5. 已核实掉的两处「待核实」

**R8.13 / R8.14 通知文案语言 → 不需要改。**
`app/schemas/notification.py` 的 `Notification.localized()` 已经用 `tr(title_key, **title_params)` 重渲染，且**不传 locale**（对比 `NotificationService._message()` 里显式写了 `locale=DEFAULT_LOCALE`）——设计意图就是按请求语言输出。前端 `Notification` 类型只有 `title` / `content`，拿到的就是已本地化结果。**实施时只需抽查 `/notifications` 路由确实调了 `localized()` 而不是直接 `model_validate()`。**

**R13.1 重新投稿入口 → 确认不存在。**
`Upload.tsx` 的 `duplicateSubmissionTarget` / `existingSubmissionId` 是「已有未关闭投稿」的冲突提示，不是预填重投；所有表单 state 都是空字符串初始化，不读 query param。

**拍板：用 `/upload?from=<submissionId>` 实现** —— Upload 读 `from`，取那条已关闭投稿的快照预填仓库地址、插件名、简介、分区、标签。不新建页面、不新建后端端点（详情端点已有）。

R13.7 的 `_ensure_repository_available` 约束是 `status != CLOSED`，原投稿已关闭理论上不冲突，实施时验证。

## 6. 原型拍板项

下一步是做前端可交互原型。用户明确要求的节奏：**先拍板 → 做原型 → 再给反馈，不要逐条问**。已定：

- 路由 `/prototype/review-ux`，自包含、mock 数据、不调 API，顶部切「开发者视角 / 审核员视角」
- **用语义 token**（`bg-card` / `text-muted-foreground` / `border-border`），不要抄现有硬编码 `bg-[#10101b]`
- Sheet 宽度 `sm:max-w-[520px]`
- 作者侧意见正文超过 6 行折叠，线程区自己滚动（弹窗主区约 780px，详情面板已占掉一半，高度是真实约束）
- 常规响应节奏文案（逐字）：「审核由志愿者维护，通常在 3–7 天内给出第一次反馈。如果超过两周没有进展，可以在这条投稿里留言催一下。」
- 重新投稿入口说明（逐字）：「这次投稿已经关闭。你可以基于它重新提交一份，仓库地址、插件名、简介、分区和标签会自动带过来，只需要更新 commit。」
- 注意：硬编码中文可能被构建的文案检查拦住，先查豁免机制，不要让 `npm run build` 挂掉

## 7. 实施顺序（依据「对开发者侧体验的实际增益」，不按技术层）

1. 改动 8 + 9 —— 补通知，消除「系统认定该你动手却不通知你」
2. 改动 11 —— 等待可见性
3. 改动 10 —— 通知深链（改动 1 的前置）
4. 改动 1 —— finding 对话
5. 改动 12 —— 驳回后的去路
6. 改动 7 —— 用语。碎片 key 合并与 `evidence` 中英混排优先；`Revision → 第 N 稿` 收益最低、连带面最大（牵动 `review.json` 数十处「本申请 / 原申请」与 e2e 断言），放最后
7. 改动 3 —— severity 两侧同词
8. 改动 2 / 4 / 5 / 6 —— 审核员侧

改动 4 与改动 8 一起做（「审核员改写意见」与「作者被告知意见变了」是同一件事的两半）。

## 8. 工作区陷阱（务必先看）

`/home/yun_wan/python_programe/neko_plugin_market/N.E.K.O_plugin_py` 是同项目的**另一份较旧检出**，文件路径与本 worktree 完全重名。本次会话因此吃过三个亏：

1. 读到旧版 `ReviewWorkspace.tsx`（约 400 行、无 `copy()` 国际化、无 `ReviewApprovalGatePanel`、左栏是 status 下拉），而真实版本是 874 行
2. `grep_search` 是工作区范围的，够不到不在工作区里的 worktree —— 搜索能力整段丢失
3. 子代理跟着读错副本，细化 Requirement 3 时回报「`SubmissionDetailWorkspace.tsx` 不存在、`severityMeta` 是中文常量不是 i18n」，对真实目标是错的

**处理：把本 worktree 加进工作区，把 `N.E.K.O_plugin_py` 移出去。** `/home/yun_wan/python_programe/N.E.K.O`（本体，`neko-plugin check` CLI 所在）保留。

## 9. 其它需要记住的约束

- **不部署生产。** 生产尚未部署 #96 / #97 / #99 / #100，用户明确要求「先别急上线」。
- **保留 SQLite 兼容与测试路径。** 生产用 PostgreSQL ≠ 可以删 SQLite 方言、迁移或测试支持。
- 新增文案必须同时进 `zh-CN` 与 `en-US`，构建会检查硬编码文案；沿用现有 `auto.*` key 风格，不改命名约定。
- 管理员侧 `reviewPaginationPresentation` 的英文模板拼接 bug（渲染出 `Page 1/1· Total 1current queue applications`）留独立小 PR。
- 四个概念的边界不要混：结构化审核意见 / 投稿级审核沟通 / 插件公开评论 / 插件 Issue。
