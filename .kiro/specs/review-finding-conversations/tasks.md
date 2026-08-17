# Implementation Plan: review-finding-conversations

## 实施说明

- **分支**：从 `project/main` 新开分支，**不**基于已合并的 `feat/conversation-surfaces-v1`。
- **不部署生产。** 本计划只到代码与自动化测试为止。
- **工作区路径**：所有代码路径均相对当前 worktree
  `/home/yun_wan/python_programe/neko_plugin_market/market-postgresql-readiness`。
  `/home/yun_wan/python_programe/neko_plugin_market/N.E.K.O_plugin_py` 是同项目另一份较旧检出、文件路径完全重名，**不要**在那里改动或读取参考实现（`ReviewWorkspace.tsx` 真实版本 873 行、含 `copy()` 国际化与 `ReviewApprovalGatePanel`；读到约 400 行的版本说明打开了错误副本）。
- **SQLite 必须继续可用**：生产用 PostgreSQL 不等于可以删 SQLite 方言、迁移或测试路径。
- **任务顺序照 design.md「实施顺序」**，按对插件开发者体验的实际增益排，不按技术层。改动 4 与改动 8 合并在同一组，因为「审核员改写意见」与「作者被告知意见变了」是同一件事的两半。
- **PR 切分建议**（任务分组即 PR 边界）：
  - PR 1 = 任务 1–3（通知补齐 + 意见可编辑 + 等待可见性 + 通知深链）
  - PR 2 = 任务 5–6（finding 对话 + 驳回后去路）
  - PR 3 = 任务 8–10（用语 + severity 同词 + 审核员侧四项）
- **测试范围**：只做 design.md「测试」章节的两项（授权矩阵、终态只读）与改动 8 / 9 明确要求的两条后端用例。文案改动不新增自动化测试，靠既有构建的硬编码文案检查与 `NEKO_Plugins_Market/tools/verify-i18n.mjs`。
- design.md「不做的事」章节内的一切不在任务范围内：属性测试、「门禁不受消息影响」的守卫测试、三栏断点重写、主题 hex 迁移、移动端导航、站外通知、完整路由化、多档响应式 Playwright spec。

---

## Tasks

- [x] 1. 补齐意见与关闭通知，并接上意见编辑（改动 8 + 9 + 4）
  - [x] 1.1 对齐 `add_comment` / `set_comment_resolved` 的通知判断与责任方判定
    - `app/services/review_notification_service.py`：移除新增意见与重开意见通知路径上的 `severity in {CRITICAL, MAJOR}` 前置条件，改为任何意见都投递；为「新增」「重开」各用一组独立 title / content key，key 名与方法名中不得含 `blocking`
    - `dedupe_key` 由「投稿标识 + 意见标识 + 事件类型」共同决定，保证同一意见同一事件不产生第二条、不同意见或不同事件互不去重
    - `app/services/submission_review_service.py` 的 `_review_progress` 责任方判定保持原样，不为 `unresolved` 引入 severity 过滤
    - 同步后端 i18n 文案
    - _Requirements: 9.1, 9.2, 9.4, 9.5, 9.6, 9.7, 9.8_

  - [x] 1.2 为 `update_comment` 补「意见内容已更新」通知
    - `app/services/submission_review_service.py` 的 `update_comment` 调用通知服务；`review_notification_service.py` 新增对应方法，独立 title / content key，key 名与方法名不含 `blocking`
    - `dedupe_key` 同 1.1 规则；沿用 `_notify_author` 的「操作者即作者则跳过」守卫
    - _Requirements: 9.3, 9.4, 9.5, 9.6, 9.7_

  - [x] 1.3 `concluded` 增加 `CANCELED` / `SUPERSEDED` 分支
    - `app/services/review_notification_service.py` 的 `concluded` 为这两个决定走同一条「投稿已关闭」通知分支，title / content key 独立于 `APPROVED` / `REJECTED`
    - `dedupe_key` 由「投稿标识 + 结束决定」决定；其余决定保持既有不投递行为，不改状态流转
    - 依赖 `_notify_author` 既有守卫使作者自己 `withdraw` 与提交新稿触发的 `SUPERSEDED` 不通知本人
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6_

  - [x]* 1.4 后端用例：新增 minor 意见 → 作者收到通知
    - 落在 `tests/` 既有审核通知测试文件中，覆盖 minor 与 nitpick 两个取值
    - _Requirements: 9.1_

  - [x]* 1.5 后端用例：审核员关闭 → 通知；作者撤回 → 无通知
    - 同一用例内两条路径对照，断言通知记录条数
    - _Requirements: 10.1, 10.6_

  - [x] 1.6 前端接上已有的 `PATCH /admin/review/comments/{comment_id}`
    - `NEKO_Plugins_Market/src/services/admin/review.ts` 补 `updateReviewComment(commentId, payload)`
    - `reviewQueries` 的 `useReviewMutations` 补 `updateComment`，成功后失效该投稿的审核意见查询
    - 后端不改动
    - _Requirements: 4.3, 4.5_

  - [x] 1.7 finding 卡片内联编辑表单
    - `NEKO_Plugins_Market/src/pages/admin/ReviewWorkspace.tsx`：意见卡片加「编辑」入口，展开以当前 `severity` / `target_area` / `target_ref` / `body` 为初始值的内联表单；无 open case 时不呈现该入口
    - 提交中禁用提交、成功后关闭表单、失败保留字段值并就地报错、取消恢复原内容
    - 新增文案同时进 `zh-CN` 与 `en-US`，沿用 `auto.*` key 风格
    - _Requirements: 4.1, 4.2, 4.4, 4.5, 4.6, 4.7_

- [x] 2. 等待可见性（改动 11）
  - [x] 2.1 提取共享等待时长函数
    - 把 `NEKO_Plugins_Market/src/admin/reviewWorkspacePresentation.ts` 的 `reviewSubmissionWaitLabel` 提取为两侧共用模块（如 `src/lib/submission-wait.ts`），`reviewWorkspacePresentation.ts` 改为再导出，`ReviewWorkspace.tsx` 与 `test/review-workspace-presentation.test.ts` 的现有断言保持通过
    - 起点为 `submitted_at`，缺失时回退 `created_at`；当前时间为渲染时刻，保持分档结果两侧一致
    - _Requirements: 12.2_

  - [x] 2.2 作者侧概览状态卡显示等待时长与响应节奏
    - `NEKO_Plugins_Market/src/components/submissions/SubmissionDetailWorkspace.tsx`：在概览分区已有状态卡内，与状态标题及「接下来由谁处理」并置显示等待时长；终态改为「自提交至定案的总耗时」；草稿态两条文案都不显示
    - 同一状态卡内加一句静态响应节奏文案，不做任何统计或按投稿计算，措辞需说明志愿者运营且不构成 SLA。定稿文案（逐字）：「审核由志愿者维护，通常在 3–7 天内给出第一次反馈。如果超过两周没有进展，可以在这条投稿里留言催一下。」
    - 文案同时进 `zh-CN/submission.json` 与 `en-US/submission.json`
    - _Requirements: 12.1, 12.3, 12.4, 12.5, 12.6_

- [x] 3. 通知深链到具体分区与意见（改动 10）
  - [x] 3.1 后端 `target_url` 带分区与意见参数
    - `app/services/review_notification_service.py`：`_notify_author` 与 `automated_check_finished` 的 `target_url` 在既有 `?submission={id}` 之后按事件类型附加 —— 检查失败 `&section=checks`；意见相关 `&section=feedback&finding={finding_id}`；结论 `&section=overview`
    - 只扩展现有 query param，不新增投稿详情独立路径
    - _Requirements: 11.1, 11.2, 11.3, 11.5_

  - [x] 3.2 我的插件页读取 `section` / `finding` 参数
    - `NEKO_Plugins_Market/src/pages/MyPlugins.tsx`：自动打开投稿详情时以 URL 的 `section` 作为初始分区（合法取值 `overview` / `checks` / `feedback` / `messages` / `revisions` / `activity`），缺失或非法回落 `overview` 且不中断自动打开；把 `finding` 传给投稿详情
    - 保留「同一会话对同一 submission 只自动打开一次」的既有行为
    - _Requirements: 11.6, 11.8, 11.9_

  - [x] 3.3 投稿详情接受初始分区与初始选中意见
    - `SubmissionDetailWorkspace.tsx` 接收初始分区与 `finding`，以该条意见作为审核意见分区的初始选中项
    - `finding` 不存在或不属当前投稿时，打开审核意见分区、保持无选中，并显示该意见不可访问的提示
    - _Requirements: 11.7, 11.10_

- [x] 4. Checkpoint（PR 1 收口）
  - Ensure all tests pass, ask the user if questions arise.

- [x] 5. 每条审核意见可对话（改动 1）
  - [x] 5.1 模型与迁移
    - `app/models/conversation.py`：`ConversationKind` 增加 `REVIEW_FINDING`；新增 `ReviewFindingConversation` 懒建链接表（`comment_id` / `conversation_id` 各自唯一，`ondelete="CASCADE"`），照抄 `SubmissionReviewConversation`；`Conversation` 加 `review_finding` 关系（`uselist=False`）
    - 不动 `plugin_review_comments` 表结构、不加 `conversation_id` 列、不做回填；`ConversationMessage` 零新增列
    - 新迁移 `alembic/versions/20260816_0001_review_finding_conversations.py`，`down_revision = "20260815_0002"`。upgrade：建表 + PostgreSQL 在 `autocommit_block()` 内 `ALTER TYPE conversationkind ADD VALUE IF NOT EXISTS 'REVIEW_FINDING'`（与 `20260815_0002` 同写法）；SQLite 的 `conversations.kind` 为 `VARCHAR(17)`、`REVIEW_FINDING` 14 字符无需扩容，在迁移里写成注释。downgrade 仅 drop table，不回删 PostgreSQL enum 值
    - _Requirements: 1.1_

  - [x] 5.2 `ConversationSurfaceService` 的 finding 方法
    - `app/services/conversation_surface_service.py`：在既有类上加 `finding_thread()` / `add_finding_message()` 与私有 `_finding_link()`，与 `submission_thread` / `add_submission_message` / `_submission_link` 同构；首次发言时懒建会话与链接
    - 可写规则直接复用 `_WRITABLE_SUBMISSION_STATUSES`，不新增第二条判定；`can_moderate=False`；终态复用 `SubmissionConversationReadOnlyError`；SQLite 写序列化复用 `_serialize_sqlite_write`
    - 不新建 service 类
    - _Requirements: 1.1, 1.2, 1.3, 1.4_

  - [x] 5.3 四个端点
    - `app/routers/conversation_surfaces.py` 增加审核员侧 GET / POST `/admin/review/findings/{finding_id}/conversation[/messages]`（依赖 `plugin:review`）与作者侧 GET / POST `/review/submissions/{submission_id}/findings/{finding_id}/conversation[/messages]`（`require_verified_user` + `submission.author_id == actor.id`）
    - 作者侧额外校验 `finding.case.submission_id == submission_id`，不匹配返回 404 且响应不含任何消息内容；异常→HTTP 映射复用同文件既有分支（终态写入 409）
    - _Requirements: 1.2, 1.3, 1.4, 1.5, 1.6_

  - [x] 5.4 finding schema 加会话摘要
    - `app/schemas/`：审核员侧 `ReviewComment` 与作者侧 `SubmissionWorkspaceFeedbackItem` 各加 `thread: { conversation_id, message_count, last_message_at, can_reply } | null`；`message_count` 直接读 `Conversation.message_count`
    - 列表路径用一次批量查询装配，不做 N+1；尚无会话的意见 `thread` 为 `null`
    - _Requirements: 1.7, 1.13_

  - [x] 5.5 线程消息通知
    - 照抄 `add_once` 模式新增通知类型 `review_finding_conversation.message`，投给该线程对侧参与者；`target_url` 按收件人角色分化 —— 作者侧指向投稿详情并带 `section=feedback&finding={id}`，审核员侧指向审核工作台的该条意见
    - 后端 i18n 文案同步
    - _Requirements: 1.11, 11.4_

  - [x] 5.6 前端服务层
    - `NEKO_Plugins_Market/src/services/conversations.ts` 补 finding 线程的读取与发送（两侧端点各一组），并接入查询失效
    - _Requirements: 1.2, 1.3_

  - [x] 5.7 `ReviewFindingThreadPanel` 组件
    - 新建 `NEKO_Plugins_Market/src/components/review/ReviewFindingThreadPanel.tsx`，内部包一层既有 `components/conversations/ConversationPanel`，props 为 `{ submissionId, findingId, audience: "reviewer" | "author" }`，按 `audience` 切端点
    - `can_reply=false` 时渲染完整历史且不呈现输入框；发送失败时展示失败原因并保留输入框已填内容
    - 线程区自行滚动（弹窗主区高度是真实约束）；新增文案同时进 `zh-CN` 与 `en-US`
    - _Requirements: 1.3, 1.14_

  - [x] 5.8 审核员侧 Sheet 接入
    - `ReviewWorkspace.tsx`：右栏 finding 卡片加「讨论(n)」入口，打开既有 `components/ui/sheet`（`sm:max-w-[520px]`）渲染该条意见线程；一次只展开一条，点另一条时关闭当前并在同一 Sheet 中展开新的
    - 不改三栏布局、不改断点
    - _Requirements: 1.8, 1.9_

  - [x] 5.9 作者侧内联接入
    - `SubmissionDetailWorkspace.tsx`：把线程内联进审核意见分区右侧详情面板（`lg:grid-cols-[350px_minmax(0,1fr)]` 的右侧），展示当前选中意见的线程；意见正文超过 6 行折叠
    - _Requirements: 1.10_

  - [x] 5.10 投稿级审核沟通描述文案改写
    - `catalog:auto.reviewConversation.description` 改为「不针对具体审核意见的沟通」，`zh-CN` / `en-US` 同步；`SubmissionConversationPanel` 保留，两侧继续共用同一批 key，不拆命名空间
    - _Requirements: 1.12_

  - [x]* 5.11 授权矩阵测试
    - 审核员 / 作者 / 无关用户 × 读 / 写，各自预期状态码；含跨投稿 `(submission_id, finding_id)` 不匹配返回 404 且响应不含消息内容
    - _Requirements: 1.5, 1.6_

  - [x]* 5.12 终态只读测试
    - 投稿进终态后发消息返回 409 且无数据变更（不新增消息、不创建会话与链接记录）；读取仍返回完整历史且 `can_reply=false`
    - _Requirements: 1.3, 1.4_

- [x] 6. 驳回后的去路（改动 12）
  - [x] 6.1 `/upload?from=<submissionId>` 预填与确认门
    - `NEKO_Plugins_Market/src/pages/Upload.tsx` 读取 `from`，取该已关闭投稿的详情（既有端点，不新建后端端点、不新建页面），**仅**预填仓库地址、插件名、简介、分区、标签
    - 作者未确认预填内容前提交不可用；新 commit 为空时提交不创建投稿、提示需要填写新 commit、保留已预填与已确认内容；创建失败（含同一作者+同一仓库仍有未关闭投稿）时展示失败原因并保留内容
    - 验证子项：确认 `_ensure_repository_available` 的「一个作者+一个仓库只允许一条未关闭投稿」约束（判定为 `status != CLOSED`）不阻止基于已关闭投稿创建新投稿，并把结论记进本任务的 commit message 或 PR 描述
    - 文案 `zh-CN` / `en-US` 同步
    - _Requirements: 13.5, 13.6, 13.7, 13.9, 13.10, 13.11_

  - [x] 6.2 投稿详情驳回态入口与文案
    - `SubmissionDetailWorkspace.tsx`：在概览分区审核结论区块内、该区块其他操作入口之前新增「基于这次投稿重新提交」入口，链接到 `/upload?from=<submissionId>`；结论不是驳回时不呈现
    - 改写 `thisIsAnOpinionRetainedInTheReview` 的下一步指引，指向该入口，取代「回上传页从零重填五项内容」的表述。定稿说明文案（逐字）：「这次投稿已经关闭。你可以基于它重新提交一份，仓库地址、插件名、简介、分区和标签会自动带过来，只需要更新 commit。」
    - 验证子项：`Upload.tsx` 的 `duplicateSubmissionTarget` / `existingSubmissionId` 是冲突提示而非预填重投，确认没有既有入口需要改为「移动位置」；若发现已存在入口则改为把它移到该区块首位
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.8_

- [x] 7. Checkpoint（PR 2 收口）
  - Ensure all tests pass, ask the user if questions arise.

- [x] 8. 开发者侧用语一致性与可读性（改动 7）
  - 内部顺序按 design.md：碎片 key 合并与 `evidence` 中英混排优先，`Revision → 第 N 稿` 放最后
  - 每一子任务改完即跑 `NEKO_Plugins_Market/tools/verify-i18n.mjs` 与构建的硬编码文案检查；不为文案改动新增自动化测试
  - [x] 8.1 碎片 key 合并为带插值的完整句
    - `zh-CN` / `en-US` 的 `submission.json` 等：把 `strip`、`groupRecord`、`articleTheCompleteHistoryRemainsInMarket`、`theyDoNotFormSeparateDevelopmentTasks`、`currentReviewVersion`、`marketAuditor` 六个碎片 key 各自并入一条带插值变量的完整句 key，删除原碎片 key 与对应的字符串拼接调用
    - 合成后文案值不以「，」「；」「·」或未配对括号开头结尾；两侧键集与每个 key 的插值变量名集合完全一致
    - _Requirements: 8.6, 8.7_

  - [x] 8.2 清掉裸英文内部术语与三句系统哲学说明
    - 按术语表把中文文案里以裸英文出现的内部术语（`evidence` 等）替换为中文用词；`commit` / `SHA` / `GitHub` / `Actions` / `Release` 原样保留
    - 删除 `machinesProvideEvidenceAndDoNotReplaceHuman`、`usedForTracingAndTroubleshootingWithoutPretendingTo`、`structuredReviewCommentsNotMixedWithSystemLogs` 三个 key 及其前端全部引用，删除后指向这三个 key 的调用为 0 处
    - _Requirements: 8.2, 8.5, 8.15_

  - [x] 8.3 文案值清理：JSX 缩进、省略号、加载态
    - 清掉文案值里被吃进去的换行符、制表符与连续两个及以上空格（如 `theAbilityToDirectlyReplyToTheReviewer`）
    - 中文省略号统一 `…`，`...` 与 `。。。` 出现 0 次；`zh-CN` 加载态统一「正在加载…」，「加载中」「载入中」等写法 0 次
    - _Requirements: 8.8, 8.9, 8.10_

  - [x] 8.4 `review.json` 诊断指引与重复 key
    - 按术语表校订 `submissionReviewPresentation` 命名空间下 `presentSubmissionReviewProgress` 与 `diagnosticGuidance()` 涉及的 16 条诊断指引用词，**保持**每条原有的「是否需要作者动手」判定与祈使语气不变（这些指引的表述意图已经是对的，只改用词）
    - 合并语义重复的数字后缀 key（`stillExists` / `stillExists2`、`resolved` / `resolved2`）为单个 key 并更新全部引用
    - _Requirements: 8.11, 8.16_

  - [x] 8.5 `admin.json` 术语同步
    - `admin.json` 中出现术语表登记概念的地方按术语表替换，避免两侧再次分叉；不改 `reviewPaginationPresentation` 的模板拼接逻辑（英文模板拼接 bug 留独立小 PR）
    - _Requirements: 8.12_

  - [x] 8.6 通知本地化抽查与前端渲染
    - 抽查 `/notifications` 相关路由确实对通知调用 `Notification.localized()`（它用 `tr(title_key, **title_params)` 且不传 locale，按请求语言输出）而不是直接 `model_validate()`；把结论记进 commit message 或 PR 描述
    - 若抽查结论为前端拿到的是 `NotificationService._message()` 以 `DEFAULT_LOCALE` 定型的 `title` / `content`，则改为按当前界面语言从 `title_key` / `content_key` / `params` 渲染
    - _Requirements: 8.13, 8.14_

  - [x] 8.7 `Revision → 第 N 稿` 与投稿/申请用词全量替换（连带面最大，放最后）
    - 按术语表替换 `zh-CN/submission.json` 及我的插件页、投稿详情引用的文案，被替换的旧用词（`Revision` / `版本更新` / `当前审核版本`、`申请`、`快照`、`证据`、`结构化…`、`下一方`、`非当前意见`、`锁定 commit`、`提交 ref`、`channel`、`协议`、`投稿者` 等）在这些文案值中出现 0 次；en-US 侧 `Revision N` 保留
    - `MyPlugins.tsx` 页面标题改「我的插件投稿」，审核 tab 改「审核中的投稿」
    - 连带修 `review.json` 中数十处「本申请 / 原申请」与受影响的 e2e 断言
    - _Requirements: 8.1, 8.3, 8.4, 8.7_

- [x] 9. severity 两侧同词（改动 3）
  - [x] 9.1 新增严重程度模块
    - 新建 `NEKO_Plugins_Market/src/lib/review-severity.ts`，导出 `reviewSeverityLabel` / `reviewSeverityClass` / `reviewSeverityOptions`；选项恰好 4 项、按 `critical` / `major` / `minor` / `nitpick` 排列
    - 标签文字直接复用作者侧 `severityMeta()` 已用的四个 key（`submission:auto.submissionDetailWorkspace.{mustBeRepaired,importantQuestions,generalAdvice,detailedSuggestions}`），零新增 i18n key
    - _Requirements: 3.1, 3.2, 3.3_

  - [x] 9.2 审核工作台接入
    - `ReviewWorkspace.tsx` 删除硬编码 `severityOptions` 与 `severityClass`，改引用严重程度模块；下拉框不再出现英文 `Critical` / `Major` / `Minor` / `Nitpick`
    - finding 卡片的 `{comment.severity}` / `{comment.target_area}` 原始枚举渲染改为本地化标签，`target_area` 复用作者侧 `targetAreaLabels()` 以保证逐字一致
    - 取值不属已定义枚举时显示原文并保持卡片其余内容可见
    - _Requirements: 3.4, 3.5, 3.6, 3.8_

  - [x] 9.3 投稿详情接入
    - `SubmissionDetailWorkspace.tsx` 的 `severityMeta()` 改为引用严重程度模块，四个取值的渲染文字与样式类与改造前逐字一致（作者侧零可见变化）
    - _Requirements: 3.7_

- [x] 10. 审核员侧流程修正（改动 2 / 5 / 6）
  - [x] 10.1 决策区上移与顺序修正
    - `ReviewWorkspace.tsx`：决策区从中栏第 11 位移到标题状态卡正下方、其余全部区块之前；区块内顺序改为「结论摘要 Textarea → 门禁阻塞原因摘要 → 通过 / 例外通过 / 拒绝」，结论摘要在 DOM 与视觉顺序上均先于三个按钮
    - `approvalGate.blockers` 就地逐条渲染文字说明，使审核员无需查看 `ReviewApprovalGatePanel` 即可读到全部阻塞原因
    - 只做两态：存在 open case → 展开态（三件齐全）；不存在 → 收起态（仅一行指明后续处理方，不渲染 Textarea 与三个按钮；`status === "submitted"` 时收起态内渲染「接手人工审核」按钮）
    - 决策区之外的中栏区块相对顺序保持不变；不做 phase 驱动的信息架构重排
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7_

  - [x] 10.2 归档卡片「查看详情」
    - `NEKO_Plugins_Market/src/pages/admin/ReviewArchive.tsx`：每张卡片加「查看详情」链接到 `/admin/review/workspace?submission={id}`，当前标签页内导航、不开新标签页
    - 快照有 `repo_url` 时保留既有 GitHub 外链并与新链接同时可见；无 `repo_url` 时不渲染外链但仍渲染「查看详情」
    - _Requirements: 5.1, 5.2, 5.3, 5.4_

  - [x] 10.3 已关闭投稿在工作台只读呈现
    - `ReviewWorkspace.tsx`：去掉 `status === "closed"` 时 `navigate("/admin/review/archive", { replace: true })`，改为在中栏渲染只读归档视图，展示快照信息、状态标识与最终 `decision`
    - 无 open case 时：意见线程只读（不渲染新增 / 编辑 / 解决意见的控件），不渲染决策区与意见输入区
    - `draft` 分支重定向到 `/admin/review/overview` 并 replace 历史记录，保持不变；投稿不存在或详情加载失败时在中栏显示错误提示 + 返回归档页链接，不自动重定向
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6_

  - [x] 10.4 空态与选中态一致
    - `ReviewWorkspace.tsx`：`detail` 不再按 status 置 `null`，直接用 `loadedDetail`；中栏不因 `status` 或 `next_actor` 取值改显未选择空态
    - 选中项被当前队列筛选（`reviewer` / `author` / `system` / `all`）排除时，中栏继续渲染该项详情，左栏列表上方显示提示条，内容包含该投稿 `next_actor` 对应的队列名称，并提供切到「全部进行中」（`all`）的按钮，切换后保持选中项不变
    - 只在 `activeSelectedId === null` 时显示「请选择一个审核申请」空态；使 `aria-pressed` 为 `true` 的列表项至多 1 项且与中栏渲染的投稿一致，中栏未渲染详情时为 0 项
    - 详情加载失败时中栏显示可重试提示、保留左栏选中高亮、不显示未选择空态
    - 新增文案同时进 `zh-CN` 与 `en-US`
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8_

- [x] 11. Final checkpoint（PR 3 收口）
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- 标 `*` 的子任务为可选，可为更快的 MVP 跳过；本 spec 中它们全部是 design.md「测试」章节明确要求的四条后端用例。
- 每个任务都标注了它覆盖的 Requirement 编号，13 条需求的验收标准由任务 1–10 完整覆盖。
- 三个 checkpoint 对应三个 PR 的收口点。
- Requirement 8.13 / 13.1 / 13.9 属实施团队核实义务，已分别落到任务 8.6、6.2、6.1 的验证子项里，不单列为顶层任务。
- 文案类改动（任务 8）不新增自动化测试，验证手段是 `NEKO_Plugins_Market/tools/verify-i18n.mjs` 的键集与插值变量校验，加上构建已有的硬编码文案检查。注意原型/新增中文硬编码可能被该检查拦住，先确认豁免机制再改，别让构建挂掉。

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.6"] },
    { "id": 1, "tasks": ["1.2", "1.7"] },
    { "id": 2, "tasks": ["1.3", "2.1"] },
    { "id": 3, "tasks": ["1.4", "1.5", "2.2"] },
    { "id": 4, "tasks": ["3.1"] },
    { "id": 5, "tasks": ["3.2", "3.3"] },
    { "id": 6, "tasks": ["5.1"] },
    { "id": 7, "tasks": ["5.2"] },
    { "id": 8, "tasks": ["5.3", "5.4"] },
    { "id": 9, "tasks": ["5.5", "5.6"] },
    { "id": 10, "tasks": ["5.7"] },
    { "id": 11, "tasks": ["5.8", "5.9", "5.10"] },
    { "id": 12, "tasks": ["5.11", "5.12"] },
    { "id": 13, "tasks": ["6.1"] },
    { "id": 14, "tasks": ["6.2"] },
    { "id": 15, "tasks": ["8.1"] },
    { "id": 16, "tasks": ["8.2"] },
    { "id": 17, "tasks": ["8.3"] },
    { "id": 18, "tasks": ["8.4", "8.5"] },
    { "id": 19, "tasks": ["8.6"] },
    { "id": 20, "tasks": ["8.7"] },
    { "id": 21, "tasks": ["9.1"] },
    { "id": 22, "tasks": ["9.2", "9.3"] },
    { "id": 23, "tasks": ["10.1"] },
    { "id": 24, "tasks": ["10.2", "10.3"] },
    { "id": 25, "tasks": ["10.4"] }
  ]
}
```
