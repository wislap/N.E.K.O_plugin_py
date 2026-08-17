# Requirements Document

## Introduction

本文档从 `design.md` 反推需求。设计的目标是 UI / UX 改进：理顺两条被打断的交互流程——插件开发者在投稿详情里「看到意见 → 回应 → 修」，审核员在工作区里「读完 → 判断 → 决策」。手段是给每条结构化审核意见挂一条对话线程，加上一组流程、文案与通知修正。

需求覆盖设计中的全部 12 项改动。多数需求的受益方是**插件开发者**（提交插件的外部用户），少数是审核员与管理员。

审批与否是管理员的人类判断。意见线程的消息不接线到 `can_approve`、不接线到 `is_resolved`、不写 `PluginReviewEvent`、不进时间线——这是默认行为，本文档不为此单列需求或验收标准。

### 需求与设计改动对应

| 设计改动 | 需求 | 实施顺序（design.md「实施顺序」） |
| --- | --- | --- |
| 8 责任方与通知对齐 | Requirement 9 | 1 |
| 9 关闭与替代补通知 | Requirement 10 | 1 |
| 11 等待可见性 | Requirement 12 | 2 |
| 10 通知深链 | Requirement 11 | 3 |
| 1 每条审核意见可对话 | Requirement 1 | 4 |
| 12 驳回后的去路 | Requirement 13 | 5 |
| 7 开发者侧用语 | Requirement 8 | 6 |
| 3 severity 两侧同词 | Requirement 3 | 7 |
| 2 决策区上移 | Requirement 2 | 8 |
| 4 意见可编辑 | Requirement 4 | 8（与改动 8 一起做） |
| 5 归档可回看 | Requirement 5、Requirement 6 | 8 |
| 6 空态不说谎 | Requirement 7 | 8 |

### 范围之外

以下内容明确不在本文档的需求范围内：审批判定规则、状态机与队列责任方模型的改动；作者标记字段（如 `author_disposition`）与后端 `is_blocking` 字段；phase 驱动的信息架构重排；三栏断点重写；实时推送、Markdown、Emoji reaction、消息隐藏与恢复入口；作者侧投稿弹窗改完整路由页；硬编码深色 hex 的主题迁移；移动端导航改造；站外通知（邮件 / webhook / 推送）；i18n key 命名约定改革；管理员侧 `reviewPaginationPresentation` 的模板拼接 bug。

---

## Glossary

### 系统与组件

- **审核工作台**：审核员侧三栏页面 `ReviewWorkspace.tsx`。
- **归档页**：审核员侧已关闭投稿列表 `ReviewArchive.tsx`。
- **我的插件页**：作者侧列表页 `MyPlugins`，负责读取 URL query param 并打开投稿详情。
- **投稿详情**：作者侧投稿详情弹窗 `SubmissionDetailWorkspace.tsx`。
- **意见线程**：单条审核意见的会话通道，含后端模型 `ReviewFindingConversation`、`ConversationSurfaceService` 的 finding 方法、`conversation_surfaces.py` 的四个端点，以及前端 `ReviewFindingThreadPanel`。
- **投稿级审核沟通**：既有的 submission 级会话通道 `SubmissionConversationPanel`。
- **严重程度模块**：新增的 `src/lib/review-severity.ts`，两侧严重程度标签的单一来源。
- **审核服务**：后端 `app/services/submission_review_service.py`。
- **通知服务**：后端 `NotificationService` 与 `review_notification_service.py`。
- **文案资源**：前端 i18n 资源文件，含 `zh-CN` / `en-US` 的 `submission.json`、`review.json`、`admin.json`。
- **重新投稿入口**：基于一次已关闭投稿创建新投稿的入口与预填流程。
- **实施团队**：执行本 spec 的人；用于表述实施前的核实义务。

### 角色

- **插件开发者（作者）**：提交插件投稿的外部用户，也是投稿的 `author`。
- **审核员**：持有 `plugin:review` 权限、在审核工作台工作的人。
- **管理员**：作出审批判断的人。

### 术语表（与设计改动 7 一致）

| 概念 | 统一用词（zh-CN） | en-US |
| --- | --- | --- |
| 一次投稿内的第 N 次修改 | 第 N 稿 | Revision N |
| 提交插件这件事 | 投稿 | submission |
| 送审的代码状态 | 这次送审的代码 | — |
| 自动检查的结果记录 | 检查记录 | — |
| 审核员逐条提出的意见 | 审核意见 | — |
| 检查配置层面的失败 | 检查配置有问题，不是你的代码有问题 | — |
| 被折叠的系统记录 | 已折叠 N 条系统记录 | — |
| 原始事件 | 原始记录 | — |
| 下一责任方 | 接下来由谁处理 | — |
| 本次审核锁定的 commit | 本次审核的 commit | — |
| 提交的分支或标签 | 你提交的分支或标签 | — |
| 其他轮次的意见 | 其他轮次的意见 | — |
| 发布通道 | 发布通道 | channel |
| 开源许可 | 开源许可 | license |
| 提交人 | 作者 | author |
| 投稿详情弹窗 | 投稿详情 | — |
| 加载中 | 正在加载… | Loading… |

代码标识符、`commit`、`SHA`、`GitHub`、`Actions`、`Release` 在文案中保留原样。

---

## Requirements

### Requirement 1: 每条审核意见可对话

**User Story:** 作为插件开发者，我想就某一条具体审核意见与审核员直接往复，以便在不提交新一稿的前提下澄清这条意见到底要我改什么。

#### Acceptance Criteria

1. WHEN 审核员或该投稿作者在某条尚未创建会话的审核意见上发送消息，THE 意见线程 SHALL 为该条审核意见创建唯一的会话与链接记录。
2. WHILE 投稿处于 `SUBMITTED` 或 `IN_REVIEW` 状态，THE 意见线程 SHALL 接受该投稿作者与审核员在该投稿任一条审核意见上发送的消息并追加到该条意见的消息历史。
3. WHILE 投稿处于 `SUBMITTED` 与 `IN_REVIEW` 之外的状态，THE 意见线程 SHALL 返回该条意见的完整消息历史并将会话摘要中的 `can_reply` 置为 `false`。
4. IF 投稿处于 `SUBMITTED` 与 `IN_REVIEW` 之外的状态时收到发送消息的请求，THEN THE 意见线程 SHALL 返回 HTTP 409，且不新增消息、不创建会话与链接记录。
5. IF 请求中的投稿标识与该条审核意见所属投稿不一致，THEN THE 意见线程 SHALL 返回 HTTP 404，且不在响应中返回该条意见的任何消息内容。
6. IF 请求者既不是该投稿作者也不持有 `plugin:review` 权限，THEN THE 意见线程 SHALL 返回授权失败状态码，且不在响应中返回该条意见的任何消息内容。
7. THE 意见线程 SHALL 在审核员侧与作者侧的审核意见数据结构中提供会话摘要，包含 `conversation_id`、`message_count`、`last_message_at` 与 `can_reply`。
8. WHEN 审核员在审核工作台右栏的意见卡片上点击讨论入口，THE 审核工作台 SHALL 在 Sheet 中展开该条意见的线程。
9. WHEN 审核员在另一条意见的卡片上点击讨论入口，THE 审核工作台 SHALL 关闭当前展开的线程并在同一个 Sheet 中展开新点击那条意见的线程。
10. THE 投稿详情 SHALL 在审核意见分区右侧的详情面板中内联展示当前选中意见的线程。
11. WHEN 一条意见线程消息被发送，THE 通知服务 SHALL 向该条意见线程中的对侧参与者发送通知，其 `target_url` 按收件人角色分别指向作者侧投稿详情与审核工作台中的该条意见。
12. THE 投稿级审核沟通 SHALL 将面板描述文案表述为「不针对具体审核意见的沟通」。
13. IF 某条审核意见尚未创建会话，THEN THE 意见线程 SHALL 将该条意见数据结构中的会话摘要置为空。
14. IF 一条意见线程的消息发送失败，THEN THE 意见线程 SHALL 展示失败原因并保留输入框中已填写的内容。

---

### Requirement 2: 决策区位置与顺序

**User Story:** 作为审核员，我想在看到决策按钮之前就读到它的启用条件和被禁用的原因，以便一次完成判断而不用来回滚动。

#### Acceptance Criteria

1. THE 审核工作台 SHALL 将决策区渲染为中栏的第一个区块，位于标题状态卡之后、中栏其余全部区块之前。
2. THE 审核工作台 SHALL 在决策区内按「结论摘要输入框 → 门禁阻塞原因摘要 → 通过 / 例外通过 / 拒绝按钮」的自上而下顺序渲染，且结论摘要输入框在 DOM 顺序与视觉顺序上均先于这三个决策按钮。
3. IF 门禁存在阻塞项，THEN THE 审核工作台 SHALL 在决策区内、决策按钮之上逐条渲染阻塞原因的文字说明，使审核员无需离开决策区、无需查看 `ReviewApprovalGatePanel` 即可读到全部阻塞原因。
4. WHILE 当前投稿存在处于 open 状态的审核 case，THE 审核工作台 SHALL 将决策区渲染为展开态，即同时渲染结论摘要输入框、门禁阻塞原因摘要与通过 / 例外通过 / 拒绝三个按钮。
5. WHILE 当前投稿不存在处于 open 状态的审核 case，THE 审核工作台 SHALL 将决策区渲染为收起态，即仅渲染一行指明该投稿后续处理方的文字，且不渲染结论摘要输入框与通过 / 例外通过 / 拒绝三个按钮。
6. WHILE 决策区处于收起态且当前投稿状态为 `submitted`，THE 审核工作台 SHALL 在收起态的决策区内渲染「接手人工审核」按钮。
7. THE 审核工作台 SHALL 保持决策区之外的中栏区块相对顺序不变。

---

### Requirement 3: 严重程度两侧同词

**User Story:** 作为插件开发者，我想审核员和我看到的严重程度是同一个词，以便我们在同一条意见的线程里指称同一件事。

#### Acceptance Criteria

1. THE 严重程度模块 SHALL 为 `critical`、`major`、`minor`、`nitpick` 四个取值各提供一个本地化标签与一个样式类。
2. THE 严重程度模块 SHALL 提供一个恰好 4 项、按 `critical`、`major`、`minor`、`nitpick` 顺序排列的严重程度选项列表。
3. THE 严重程度模块 SHALL 从作者侧 `severityMeta()` 已使用的四个 i18n key（`mustBeRepaired`、`importantQuestions`、`generalAdvice`、`detailedSuggestions`）取得标签文字，且不新增任何 i18n key。
4. WHEN 审核工作台渲染审核意见卡片的 `severity`，THE 审核工作台 SHALL 显示严重程度模块返回的本地化标签，而非 `severity` 枚举原文。
5. WHEN 审核工作台渲染严重程度下拉框，THE 审核工作台 SHALL 以严重程度模块提供的选项列表作为全部可选项，且不再出现英文标签 `Critical`、`Major`、`Minor`、`Nitpick`。
6. WHEN 审核工作台渲染审核意见卡片的 `target_area`，THE 审核工作台 SHALL 显示与作者侧 `targetAreaLabels()` 逐字一致的本地化标签，而非 `target_area` 枚举原文。
7. THE 投稿详情 SHALL 通过严重程度模块取得严重程度标签与样式类，且四个取值的渲染文字与样式类与改造前逐字一致。
8. IF `severity` 或 `target_area` 的取值不属于已定义枚举，THEN THE 审核工作台 SHALL 显示该取值原文，并保持卡片其余内容可见。

---

### Requirement 4: 审核意见可编辑

**User Story:** 作为审核员，我想在发现自己写得不清楚时直接改写那条审核意见，以便作者读到的是准确的要求。

#### Acceptance Criteria

1. WHEN 审核员在审核意见卡片上点击编辑入口，THE 审核工作台 SHALL 展示以该条意见当前 `severity`、`target_area`、`target_ref`、`body` 值为初始值的内联编辑表单。
2. WHILE 当前投稿不存在处于 open 状态的审核 case，THE 审核工作台 SHALL 不在审核意见卡片上呈现编辑入口。
3. WHEN 审核员提交编辑表单，THE 审核工作台 SHALL 以表单中的 `severity`、`target_area`、`target_ref` 与 `body` 调用既有的 `PATCH /admin/review/comments/{comment_id}` 端点。
4. WHILE 一次编辑提交请求进行中，THE 审核工作台 SHALL 禁用该表单的提交操作。
5. WHEN 编辑保存成功，THE 审核工作台 SHALL 关闭该内联编辑表单并失效该投稿的审核意见查询，使该意见卡片展示更新后的 `severity`、`target_area`、`target_ref` 与 `body`。
6. IF 编辑保存失败，THEN THE 审核工作台 SHALL 保持该内联编辑表单打开、保留审核员已填写的字段值，并就地展示指示失败原因的错误提示。
7. WHEN 审核员取消编辑，THE 审核工作台 SHALL 关闭该内联编辑表单并恢复展示该条意见修改前的内容。

---

### Requirement 5: 归档卡片可进入审核详情

**User Story:** 作为审核员，我想从归档列表直接打开一次已关闭投稿的审核详情，以便回看当时的意见与结论。

#### Acceptance Criteria

1. THE 归档页 SHALL 为列表中每一张归档卡片渲染一个「查看详情」链接，其目标为 `/admin/review/workspace?submission={id}`，其中 `{id}` 为该卡片对应投稿的 `id`。
2. THE 归档页 SHALL 使「查看详情」链接在当前标签页内完成导航，不打开新标签页。
3. WHERE 归档卡片对应的快照存在 `repo_url`，THE 归档页 SHALL 保留卡片上既有的 GitHub 外链，并使其与「查看详情」链接同时可见。
4. WHERE 归档卡片对应的快照缺少 `repo_url`，THE 归档页 SHALL 不渲染 GitHub 外链，并仍然渲染「查看详情」链接。

---

### Requirement 6: 已关闭投稿在工作台只读呈现

**User Story:** 作为审核员，我想在审核工作台里以只读方式查看已关闭的投稿，以便进入详情后不会被弹回归档页。

#### Acceptance Criteria

1. WHEN 审核工作台通过 `?submission=` 打开一个 `status` 为 `closed` 的投稿，THE 审核工作台 SHALL 在中栏渲染该投稿的只读归档视图，且不触发任何页面重定向。
2. WHILE 中栏展示只读归档视图，THE 审核工作台 SHALL 显示该投稿的快照信息、状态标识与最终结论（`decision`）。
3. WHILE 当前投稿不存在处于 `open` 状态的审核 case，THE 审核工作台 SHALL 将意见线程渲染为只读列表，即不渲染新增、编辑与解决意见的操作控件。
4. WHILE 当前投稿不存在处于 `open` 状态的审核 case，THE 审核工作台 SHALL 不渲染决策区与意见输入区。
5. WHEN 审核工作台通过 `?submission=` 打开一个 `status` 为 `draft` 的投稿，THE 审核工作台 SHALL 重定向到 `/admin/review/overview` 并替换当前历史记录。
6. IF `?submission=` 指向的投稿不存在或详情加载失败，THEN THE 审核工作台 SHALL 在中栏显示说明该投稿无法打开的错误提示，并提供返回归档页的链接，且不自动重定向。

---

### Requirement 7: 空态与选中态一致

**User Story:** 作为审核员，我想左栏高亮的那一项和中栏显示的内容始终一致，以便不再遇到已有选中项却提示未选择投稿的矛盾画面。

#### Acceptance Criteria

1. WHEN 选中投稿的详情加载完成，THE 审核工作台 SHALL 在中栏渲染该投稿详情，且不因该投稿的 `status` 或 `next_actor` 取值而改为显示未选择投稿的空态提示。
2. WHILE 选中投稿被当前队列筛选（`reviewer` / `author` / `system` / `all`）排除，THE 审核工作台 SHALL 在中栏继续渲染该投稿详情。
3. WHILE 选中投稿被当前队列筛选排除，THE 审核工作台 SHALL 在左栏列表上方显示提示条，且提示内容包含该投稿当前 `next_actor` 所对应的队列名称。
4. WHILE 该提示条处于显示状态，THE 审核工作台 SHALL 在提示条内提供一个切换到「全部进行中」（`all`）队列的按钮。
5. WHEN 审核员点击该切换按钮，THE 审核工作台 SHALL 将左栏队列筛选切换为 `all` 并保持当前选中投稿不变。
6. WHEN 当前不存在选中投稿，THE 审核工作台 SHALL 在中栏显示未选择投稿的空态提示。
7. THE 审核工作台 SHALL 使左栏列表中 `aria-pressed` 为 `true` 的列表项数量至多为 1 项，且该项与中栏当前渲染的投稿为同一投稿；当中栏未渲染任何投稿详情时，该数量为 0 项。
8. IF 选中投稿的详情加载失败，THEN THE 审核工作台 SHALL 在中栏显示说明详情加载失败并可重试的提示，同时保留左栏该项的选中高亮，且不显示未选择投稿的空态提示。

---

### Requirement 8: 开发者侧用语一致性与可读性

**User Story:** 作为插件开发者，我想读到面向我的用词而不是 Market 的内部模型词，以便看完一屏就知道自己下一步该做什么。

#### Acceptance Criteria

1. THE 文案资源 SHALL 使 `zh-CN/submission.json` 以及我的插件页、投稿详情所引用的文案中，术语表登记概念一律使用术语表指定的中文用词，被替换的旧用词在这些文案值中出现 0 次。
2. THE 文案资源 SHALL 在中文文案中原样保留 `commit`、`SHA`、`GitHub`、`Actions`、`Release` 五个词形，不将其替换为中文译词。
3. THE 我的插件页 SHALL 将页面标题显示为「我的插件投稿」。
4. THE 我的插件页 SHALL 将审核 tab 标签显示为「审核中的投稿」。
5. THE 文案资源 SHALL 删除 `machinesProvideEvidenceAndDoNotReplaceHuman`、`usedForTracingAndTroubleshootingWithoutPretendingTo`、`structuredReviewCommentsNotMixedWithSystemLogs` 三个 key 及其在前端的全部引用，删除后代码中指向这三个 key 的调用为 0 处。
6. THE 文案资源 SHALL 将 `strip`、`groupRecord`、`articleTheCompleteHistoryRemainsInMarket`、`theyDoNotFormSeparateDevelopmentTasks`、`currentReviewVersion`、`marketAuditor` 六个碎片 key 各自并入一条带插值变量的完整句子 key，使合成后的文案值不以「，」「；」「·」或未配对括号开头或结尾，并删除原碎片 key 及其字符串拼接调用。
7. WHEN `zh-CN` 或 `en-US` 的 i18n key 集合发生增删，THE 文案资源 SHALL 使两侧键集与每个 key 的插值变量名集合完全一致，且 `tools/verify-i18n.mjs` 报告 0 项差异。
8. THE 文案资源 SHALL 使每个文案值不含换行符、制表符与连续两个及以上的空格。
9. THE 文案资源 SHALL 使中文文案中的省略号一律为 `…`，其中 `...`（三个半角句点）与 `。。。` 出现 0 次。
10. THE 文案资源 SHALL 将 `zh-CN` 中的加载态提示统一为「正在加载…」，「加载中」「载入中」等其他加载态写法出现 0 次。
11. THE 文案资源 SHALL 按术语表替换 `review.json` 中 `submissionReviewPresentation` 命名空间下 `presentSubmissionReviewProgress` 与 `diagnosticGuidance()` 涉及的 16 条诊断指引文案的用词，并保持每条原有的「是否需要作者动手」判定与祈使语气不变。
12. WHERE `admin.json` 中出现术语表登记的概念，THE 文案资源 SHALL 使用术语表指定的用词，且不改动 `reviewPaginationPresentation` 的模板拼接逻辑。
13. WHEN 通知渲染相关改动开始实施前，THE 实施团队 SHALL 记录核实结论，二者取其一：前端展示通知时使用存库的 `title` / `content`，或按当前界面语言从 `title_key` / `content_key` / `params` 重新渲染。
14. WHERE 核实结论为前端直接使用存库的 `title` / `content`，THE 我的插件页 SHALL 改为按当前界面语言从 `title_key`、`content_key` 与 `params` 渲染通知标题与正文。
15. THE 文案资源 SHALL 将中文文案中以裸英文出现的内部术语（如 `evidence`）替换为术语表指定的中文用词，第 2 条列出的五个 GitHub 用词不在替换范围内。
16. THE 文案资源 SHALL 将 `review.json` 中语义重复的数字后缀 key（`stillExists` / `stillExists2`、`resolved` / `resolved2`）合并为单个 key 并更新其全部引用，合并后该文件中语义重复的数字后缀 key 为 0 对。

---

### Requirement 9: 责任方与通知对齐

**User Story:** 作为插件开发者，我想在系统把责任方切给我的时候收到通知，以便不会在系统认定「轮到你处理」时毫不知情。

#### Acceptance Criteria

1. WHEN 审核员通过 `add_comment` 新增一条审核意见，THE 通知服务 SHALL 向该投稿作者投递一条站内通知，且该投递不依赖该意见的 `severity`。
2. WHEN 一条已解决的审核意见经 `set_comment_resolved` 的 reopen 路径被重新打开，THE 通知服务 SHALL 向该投稿作者投递一条站内通知，且该投递不依赖该意见的 `severity`。
3. WHEN 审核员通过 `update_comment` 修改一条审核意见的内容，THE 通知服务 SHALL 向该投稿作者投递一条表示该意见已更新的站内通知，且该投递不依赖该意见的 `severity`。
4. THE 通知服务 SHALL 为新增、重开、内容更新这三类通知分别使用互不相同的 title key 与 content key，与既有 `blocking_comment` 所用的 key 不同。
5. THE 通知服务 SHALL 不将 `blocking` 作为上述三类通知的 key 名或方法名的组成部分，因为这三类通知与 `severity` 无关。
6. THE 通知服务 SHALL 为上述每条通知构造由「投稿标识 + 意见标识 + 事件类型」共同决定的 `dedupe_key`，使同一意见的同一次事件重复触发时 `add_once` 不产生第二条通知记录，而不同意见或不同事件类型不会互相去重。
7. IF 触发上述任一意见事件的操作者就是该投稿作者，THEN THE 通知服务 SHALL 跳过该次投递并且不产生任何站内通知记录。
8. THE 审核服务 SHALL 保持 `_review_progress` 中既有的责任方判定逻辑不变，即 `counts.unresolved > 0` 时 `next_actor` 为 `author`，且不为 `unresolved` 统计引入任何 `severity` 过滤。

---

### Requirement 10: 关闭与替代补通知

**User Story:** 作为插件开发者，我想在审核员关闭我的投稿时收到通知，以便不用下次回站才发现投稿没了。

#### Acceptance Criteria

1. WHEN `_close_case` 以 `ReviewDecision.CANCELED` 结束一次投稿，THE 通知服务 SHALL 向该投稿作者投递一条表示该投稿已被关闭的站内通知。
2. WHEN 一次投稿以 `SUPERSEDED` 结束，THE 通知服务 SHALL 进入与 `CANCELED` 相同的通知分支并投递同一类站内通知。
3. THE 通知服务 SHALL 为关闭类通知使用独立于 `APPROVED` 与 `REJECTED` 的 title key 与 content key。
4. THE 通知服务 SHALL 为关闭类通知构造由「投稿标识 + 结束决定」共同决定的 `dedupe_key`，使同一次结束重复触发时 `add_once` 不产生第二条通知记录。
5. IF `review_notification_service.concluded` 收到 `APPROVED`、`REJECTED`、`CANCELED`、`SUPERSEDED` 之外的决定，THEN THE 通知服务 SHALL 保持既有的不投递行为，且不改变该次结束的决定判定与状态流转。
6. IF 结束该投稿的操作者就是该投稿作者，THEN THE 通知服务 SHALL 沿用既有 `_notify_author` 守卫跳过该次投递并且不产生任何站内通知记录。

---

### Requirement 11: 通知深链到具体分区与意见

**User Story:** 作为插件开发者，我想点开通知就落在出问题的那个分区和那条意见上，以便不用自己在投稿详情里找变化。

#### Acceptance Criteria

1. WHEN 自动检查失败产生面向作者的通知，THE 通知服务 SHALL 在该通知的 `target_url` 中，于既有 `?submission={submission_id}` 之后附带 `section=checks`。
2. WHEN 某条审核意见的创建或状态变更产生面向作者的通知，THE 通知服务 SHALL 在该通知的 `target_url` 中同时附带 `section=feedback` 与该意见的 `finding={finding_id}`。
3. WHEN 审核结论产生面向作者的通知，THE 通知服务 SHALL 在该通知的 `target_url` 中附带 `section=overview`。
4. WHEN 某条审核意见的线程产生新消息并触发面向作者的通知，THE 通知服务 SHALL 在该通知的 `target_url` 中同时附带 `section=feedback` 与该消息所属意见的 `finding={finding_id}`。
5. THE 通知服务 SHALL 仅以既有 `?submission={submission_id}` query param 机制承载 `section` 与 `finding` 参数，不新增投稿详情的独立路径。
6. WHILE 当前会话尚未对该 `submission` 触发过自动打开，WHEN 我的插件页从 URL 读取到的 `section` 参数取值属于 `overview`、`checks`、`feedback`、`messages`、`revisions`、`activity` 之一，THE 我的插件页 SHALL 以该取值对应的分区作为投稿详情的初始分区。
7. WHEN 我的插件页从 URL 读取到 `finding` 参数且该标识对应的意见属于当前 `submission`，THE 我的插件页 SHALL 以该条意见作为审核意见分区的初始选中项。
8. IF URL 中缺少 `section` 参数，THEN THE 我的插件页 SHALL 沿用既有的 `overview` 分区作为初始分区。
9. IF URL 中 `section` 参数取值不在上述六个合法取值之内，THEN THE 我的插件页 SHALL 以 `overview` 分区作为初始分区，且 SHALL 不因此中断投稿详情的自动打开。
10. IF URL 中 `finding` 参数对应的意见不存在或不属于当前 `submission`，THEN THE 我的插件页 SHALL 打开审核意见分区并保持无选中意见的状态，且 SHALL 显示提示说明该意见不可访问。

---

### Requirement 12: 等待可见性

**User Story:** 作为插件开发者，我想在回站那一眼就知道自己等了多久、常规要等多久，以便在只有站内通知的情况下不必反复猜测。

#### Acceptance Criteria

1. WHILE 投稿处于尚未定案的审核流程中，THE 投稿详情 SHALL 在概览分区已有的状态卡内、与状态标题及「接下来由谁处理」并置显示一条等待时长文案，不新增独立页面或独立分区。
2. THE 投稿详情 SHALL 通过与审核员侧 `reviewSubmissionWaitLabel` 共用的同一个函数生成该等待时长文案，以 `submitted_at`（缺失时回退到 `created_at`）为起点、以页面渲染时刻为当前时间，使同一投稿在同一时刻的作者侧与审核员侧显示相同的分档结果。
3. THE 投稿详情 SHALL 在同一状态卡内显示一句说明常规响应节奏的静态文案，该文案内容不随投稿数据变化，且不由任何实时统计或按投稿计算的数值生成。
4. THE 投稿详情 SHALL 在该静态文案中说明审核由志愿者运营，且不构成服务等级承诺或时限保证。
5. IF 投稿已进入终态，THEN THE 投稿详情 SHALL 以「自提交至定案时刻的总耗时」文案替换等待时长文案。
6. IF 投稿尚未提交（处于草稿状态），THEN THE 投稿详情 SHALL 既不显示等待时长文案也不显示该静态响应节奏文案。

---

### Requirement 13: 驳回后的去路

**User Story:** 作为插件开发者，我想在投稿被驳回后基于上一次内容重新提交，以便不用回上传页从零重填仓库地址、名称、简介、分区和标签。

#### Acceptance Criteria

1. THE 实施团队 SHALL 在实施本需求前核实作者侧是否已存在「基于这次投稿重新提交」入口，并记录核实结论。
2. WHERE 核实结论为该入口不存在，WHILE 投稿处于已关闭状态且审核结论为驳回，THE 投稿详情 SHALL 在概览分区审核结论区块内、该区块其他操作入口之前新增「基于这次投稿重新提交」入口。
3. WHERE 核实结论为该入口已存在，WHILE 投稿处于已关闭状态且审核结论为驳回，THE 投稿详情 SHALL 将该入口移动到概览分区审核结论区块内、该区块其他操作入口之前。
4. WHILE 投稿处于已关闭状态且审核结论不是驳回，THE 投稿详情 SHALL 不呈现该入口。
5. WHEN 作者从该入口发起新投稿，THE 重新投稿入口 SHALL 仅以上一次投稿的仓库地址、插件名、简介、分区与标签预填对应输入项。
6. WHILE 作者尚未确认预填内容，THE 重新投稿入口 SHALL 保持提交动作不可用。
7. IF 作者在新的 commit 为空时提交，THEN THE 重新投稿入口 SHALL 不创建新投稿、展示需要填写新 commit 的提示，并保留已预填与已确认的内容。
8. THE 投稿详情 SHALL 将已驳回投稿说明文案中的下一步指引指向该入口，取代回上传页从零重填五项内容的表述。
9. THE 实施团队 SHALL 在实施本需求前核实 `_ensure_repository_available` 的「一个作者与一个仓库只允许一条未关闭投稿」约束是否阻止基于已关闭投稿创建新投稿，并记录核实结论。
10. WHERE 核实结论为该约束不阻止基于已关闭投稿创建新投稿，WHILE 原投稿处于已关闭状态，THE 重新投稿入口 SHALL 为同一作者与同一仓库创建新投稿。
11. IF 创建新投稿失败，包括同一作者与同一仓库仍存在未关闭投稿的情形，THEN THE 重新投稿入口 SHALL 展示失败原因、保留已预填与已确认的内容，并不创建新投稿。
