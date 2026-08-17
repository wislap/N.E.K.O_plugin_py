# Design Document: review-finding-conversations

## Overview

这是一份 UI / UX 改进设计，目标是理顺两条被打断的交互流程：审核员在工作区里「读完 → 判断 → 决策」，作者在投稿详情里「看到意见 → 回应 → 修」。手段有两个：一是让每条结构化审核意见（review finding）拥有自己的对话线程，把「就这一条意见往复」从 submission 级兜底通道里拿出来；二是五处流程修正（决策区位置、severity 词汇、意见可编辑、归档可回看、空态不说谎）。

**审批与否是管理员的人类判断。** 本设计不改审批判定规则、不改状态机、不给作者任何能影响门禁的旋钮。线程消息不接线到 `can_approve`、不接线到 `is_resolved`、不写 `PluginReviewEvent`、不进时间线——这些都是默认行为，不需要额外实现，也不需要额外守卫。

---

## 当前交互断点

### 审核员侧

1. **中栏堆叠与阶段无关。** `ReviewWorkspace.tsx` 自上而下固定渲染 10 个区块（标题状态 → 进度卡 → GitHub 快照 → `ReviewApprovalGatePanel` → `ReviewCheckMatrixPanel` → `ReviewFindingDiffPanel` → `ReviewEvidencePanel` → `ReviewTimeline` → `SubmissionConversationPanel` → 人工审核意见五格计数），决策按钮排在第 11 位。
2. **决策区顺序倒置。** 「例外通过」的 `disabled={isBusy || !decisionSummary.trim()}`，而 `decisionSummary` 的 Textarea 渲染在该按钮**之后**；「通过」的 `disabled={... || !approvalGate?.can_approve}`，但禁用原因在约 7 个区块之上的 `ReviewApprovalGatePanel` 里，按钮旁没有任何说明。
3. **写完意见无法就这条意见往复。** 只能用 submission 级 `SubmissionConversationPanel`，而它的描述文案自称「不替代需要解决的正式审核意见」。
4. **意见写错不能改。** 后端 `app/routers/admin/review.py:428` 已有 `PATCH /comments/{comment_id}`，前端 `src/services/admin/review.ts` 只封装了 `resolve` / `reopen`。
5. **关闭后回看无门。** `ReviewArchive.tsx` 卡片唯一出口是 GitHub 外链；而 `ReviewWorkspace` 的 `?submission=` 在 `status === "closed"` 时 `navigate("/admin/review/archive", { replace: true })`，构成闭环死路。
6. **空态说谎。** `detail` 在 status 非 `submitted` / `in_review` 时被置 `null`，选中项被踢出当前队列后中栏显示「请选择一个审核申请」，而左栏那一项仍高亮 `aria-pressed`。

### 作者侧

1. **唯一动作是提交新 Revision。** `SubmissionDetailWorkspace.tsx` 的审核意见分区里，当前可行动意见下方只有「提交修复说明和新 Revision」，并附文案「直接回复审核员的对话能力暂未开放」。
2. **申辩只能去兜底通道。** 想追问只能切到「审核沟通」分区打自由文本，而该处描述写着「不替代需要解决的正式审核意见」——两个渠道的职责定义之间有洞。
3. **severity 词汇双轨。** 审核员侧 `ReviewWorkspace.tsx` 的 `severityOptions` 硬编码英文 `Critical/Major/Minor/Nitpick`（不走 i18n），作者侧 `severityMeta()` 是「必须修复 / 重要问题 / 一般建议 / 细节建议」。共用一条线程后双方无法用同一个词指称同一条意见。此外 finding 卡片直接渲染原始枚举 `{comment.severity}` / `{comment.target_area}`，而同一个表单的 `areaOptions()` 却走了 i18n。
4. **用语泄漏内部实现，且同一概念多个叫法。** `zh-CN/submission.json` 把内部模型词直接摆给开发者：`快照`（`PluginSubmissionSnapshot`）、`证据` / `验证证据` / `证据读取任务`（`evidence_run`）、`结构化审核意见` / `结构化问题明细`、`验证契约问题`、`N 条技术活动已弱化`（activity importance 降权逻辑）、`底层原始事件`、`下一方`（`next_actor`）、`非当前意见`（`disposition`）、`锁定 commit` / `提交 ref`、`channel`。最典型一句是「这是验证契约问题，不是代码扫描失败，因此没有结构化代码问题明细。」——三个名词全是内部词汇，开发者读完不知道该做什么。另有两句在向开发者解释系统设计哲学：「机器提供证据，不替代人工决定」「用于追溯和排障，不冒充开发任务」。同概念多词：一次投稿内的第 N 次修改有 `Revision` / `版本更新` / `当前审核版本` 三种叫法；提交这件事有 `申请` / `投稿` 两套；弹窗有 `申请工作台` / `申请详情` / `插件投稿审核工作台` 三个名字；加载中有 `正在加载…` / `正在加载我的插件...` / `正在加载申请工作台` / `载入中` 四种；开源许可有 `协议` / `开源协议`；提交人有 `投稿者` / `作者` / `你`；省略号 `…` 与 `...` 在同一功能区并存。此外句子被抽取工具从中间劈开后靠代码拼接，留下这类 key：`"strip": "条"`、`"groupRecord": "组记录"`、`"articleTheCompleteHistoryRemainsInMarket": "条；完整历史仍保存在 Market。"`、`"theyDoNotFormSeparateDevelopmentTasks": "，它们没有单独形成开发任务"`、`"currentReviewVersion": " · 当前审核版本"`、`"marketAuditor": "Market 审核员 ·"`。以逗号开头、以 `·` 结尾的片段说明拼接结构本身有问题——这与管理员侧 `Page 1/1· Total 1current queue applications` 同源，中文碰巧不需要空格所以看不出来。部分文案值还把 JSX 缩进吃了进去，例：`"theAbilityToDirectlyReplyToTheReviewer": "直接回复审核员的对话能力暂未开放；更新说明会随 Revision\n                      保留。"`

### 通知侧

覆盖现状（已逐项核对代码）：

| 事件 | 通知作者 | 依据 |
| --- | --- | --- |
| 审核员接手 | 是 | `review_started` |
| 新增 critical/major 意见 | 是 | `add_comment` 中 `if data.severity in {CRITICAL, MAJOR}` |
| 新增 minor/nitpick 意见 | **否** | 不在该集合内 |
| critical/major 被重新打开 | 是 | `set_comment_resolved` 同一严重程度判断 |
| minor/nitpick 被重新打开 | **否** | 同上 |
| 意见被**修改** | **否** | `update_comment` 内无任何通知调用 |
| 通过 / 驳回 | 是 | `concluded` |
| 审核员主动关闭（CANCELED） | **否** | `concluded` 对非 approved/rejected 直接 `return` |
| 被新稿替代（SUPERSEDED） | **否** | 同上 |
| 自动检查失败 | 是 | `automated_check_finished` |
| 豁免 / 撤销豁免 | 是 | `waiver_applied` / `waiver_revoked` |

1. **系统把责任方切给作者，却不通知他。** `_review_progress` 中 `if counts.unresolved > 0: next_actor="author"`，而 `unresolved` 统计**所有严重程度**（`summarize_review_comments`；列表路径是 `PluginReviewComment.is_resolved.is_(False)`，无 severity 过滤）。只留一条 `minor` 意见就会把 `next_actor` 切成 `author`——管理员队列归入「等待作者」、作者侧概览显示「轮到你处理」——但一条通知都不发。系统单方面认定该作者动手，然后不告诉他。这条同时与改动 4 相撞：改动 4 的目的是让审核员改写不清楚的意见，而 `update_comment` 不发通知。
2. **审核员主动关闭是静默的。** `_close_case` 传 `ReviewDecision.CANCELED`，而 `concluded` 只处理 `APPROVED` / `REJECTED`。作者下次回站才发现投稿没了。
3. **只有站内通知（结构性）。** `NotificationService` docstring 即「站内通知服务。」，全类只往 `notifications` 表写行，配 `list_for_user` / `unread_count` / `mark_read` / `dismiss`，**无邮件、无 webhook、无推送**。每条通知都要求作者主动回站点开铃铛才能看到。另：`_notify_author` 的 `target_url` 恒为 `/my/plugins?submission={id}`，而 `MyPlugins` 自动打开弹窗时固定 `setSection("overview")`，所以通知永远落在概览页，作者要自己找是哪条意见有变化。

**站外通知（邮件）本轮明确不做**，已确认放到最后考虑。但正因为如此，「作者主动回站时看到的那一屏」是他唯一的信息来源，必须承担全部信息量——这是改动 11 的依据。

---

## 改动

### 1. 每条审核意见可对话

消除：审 3 / 作 1 / 作 2。

给 finding 挂一条会话线程，两侧都能在这条意见的上下文里发言。可写规则**直接复用**既有 `_WRITABLE_SUBMISSION_STATUSES = {SUBMITTED, IN_REVIEW}`，两个通道同一条规则，不新发明「且 case 为 open」的第二条判定。`can_moderate=False`，与 submission 审核沟通一致。

**审核员侧走 Sheet，不改三栏布局。** 右栏 finding 卡片加「讨论(n)」按钮打开 `components/ui/sheet`（`AdminShell` 已在用）。理由：360px 栏内放不下可读的对话（真实截图里消息已折成每行三四个字），所以线程不进那一栏——这也让三栏断点工作与本 spec 解耦。一次只展开一条。

**作者侧内联。** 直接放进审核意见分区已有的 `lg:grid-cols-[350px_minmax(0,1fr)]` 右侧详情面板，那里在 1480px 弹窗里本来就够宽。

新组件 `src/components/review/ReviewFindingThreadPanel.tsx`，内部包一层既有 `ConversationPanel`，用 `audience: "reviewer" | "author"` 切端点：

```typescript
interface ReviewFindingThreadPanelProps {
  submissionId: number;
  findingId: number;
  audience: "reviewer" | "author";
}
```

submission 级 `SubmissionConversationPanel` 保留，`catalog:auto.reviewConversation.description` 改为「不针对具体审核意见的沟通」，两侧继续共用同一批 key，不拆分命名空间。

涉及：`app/models/conversation.py`、`app/services/conversation_surface_service.py`、`app/routers/conversation_surfaces.py`、`app/schemas/`（finding 上加 `thread` 摘要）、新迁移；前端 `ReviewFindingThreadPanel`、`ReviewWorkspace.tsx`、`SubmissionDetailWorkspace.tsx`、`src/services/conversations.ts`。

### 2. 决策区上移 + 顺序修正

消除：审 1 / 审 2。

把决策区从中栏第 11 位移到标题状态卡正下方，内部顺序改为**结论摘要 Textarea → 门禁阻塞原因摘要 → 通过 / 例外通过 / 拒绝按钮**。启用条件必须出现在被它启用的控件之前；`approvalGate.blockers` 就地摘要一行，审核员不必回滚 7 个区块找禁用原因。

不做 phase 驱动的 IA 重排。中栏只区分两态：**该我决策**（存在 open case）→ 决策区展开置顶；**不该我决策** → 决策区收起为一行说明（如「等待作者提交新 Revision」）。其余区块顺序不动。

涉及：`ReviewWorkspace.tsx`。

### 3. severity 两侧同词

消除：作 3。

新增 `src/lib/review-severity.ts` 作为两侧共用的单一来源，**直接复用作者侧 `severityMeta()` 已有的 4 个 i18n key 与标签文字**（`submission:auto.submissionDetailWorkspace.{mustBeRepaired,importantQuestions,generalAdvice,detailedSuggestions}`）。零新增 key、零重命名、作者侧零可见变化。

```typescript
export type ReviewSeverity = "critical" | "major" | "minor" | "nitpick";

export function reviewSeverityLabel(severity: ReviewSeverity): string;
export function reviewSeverityClass(severity: ReviewSeverity): string;
export function reviewSeverityOptions(): Array<{ value: ReviewSeverity; label: string }>;
```

`ReviewWorkspace.tsx` 删除 `severityOptions` 与 `severityClass` 改为引用；`SubmissionDetailWorkspace.tsx` 的 `severityMeta()` 改为引用。顺手把 finding 卡片的 `{comment.severity}` / `{comment.target_area}` 原始枚举渲染改为本地化标签（`target_area` 复用作者侧已有的 `targetAreaLabels()`）。

不引入后端 `is_blocking` 字段，不做标签重命名，不暴露 overrideable。

### 4. 前端接上已有的 `PATCH /comments/{id}`

消除：审 4。

`src/services/admin/review.ts` 补 `updateReviewComment(commentId, payload)`，`reviewQueries` 的 `useReviewMutations` 补 `updateComment`，finding 卡片加「编辑」进入内联表单（severity / target_area / target_ref / body），保存后失效既有查询。后端一行不改。

### 5. 归档可回看

消除：审 5。

`ReviewArchive.tsx` 卡片加「查看详情」链接到 `/admin/review/workspace?submission={id}`；`ReviewWorkspace` 去掉 `status === "closed"` 时跳回归档页的 `navigate(..., { replace: true })`，改为在中栏渲染只读归档视图（决策区与意见输入区在无 open case 时不渲染，线程只读）。`draft` 分支的重定向保持不变。

### 6. 空态不说谎

消除：审 6。

`detail` 不再按 status 置 `null`——`loadedDetail` 直接用。当 `activeSelectedId` 指向的项被当前队列筛选排除时，中栏仍渲染该项详情，左栏顶部给一行「当前选中项不在此队列」+「切到全部进行中」按钮，让 `aria-pressed` 与实际渲染一致。真正的「请选择一个审核申请」只在 `activeSelectedId === null` 时出现。

### 7. 开发者侧用语一致性与可读性

消除：作 4。

原则先写清楚一句：**保留 commit / SHA / GitHub / Actions / Release——开发者本来就在 GitHub 上干活，这些是他们的日常词；要清掉的是 Market 自己的内部模型词。** 插件开发者是用户，不是 Market 的内部开发者。

**术语表（单一真源）**

| 概念 | 统一用词（zh-CN） | en-US | 现有混乱说法 |
| --- | --- | --- | --- |
| 一次投稿内的第 N 次修改 | **第 N 稿** | Revision N | Revision / 版本更新 / 当前审核版本 |
| 提交插件这件事 | **投稿** | submission | 申请 / 投稿 |
| 送审的代码状态 | **这次送审的代码** | — | 快照 / 前一代码快照 / 代码目标 |
| 自动检查的结果记录 | **检查记录** | — | 证据 / 验证证据 / 证据读取任务 / 技术证据 |
| 审核员逐条提出的意见 | **审核意见** | — | 结构化审核意见 / 结构化问题明细 |
| 检查配置层面的失败 | **检查配置有问题，不是你的代码有问题** | — | 验证契约问题 |
| 被折叠的系统记录 | **已折叠 N 条系统记录** | — | N 条技术活动已弱化 |
| 原始事件 | **原始记录** | — | 底层原始事件 / 展开 N 条原始事件 |
| 下一责任方 | **接下来由谁处理** | — | 下一方 / 当前由谁处理 |
| 本次审核锁定的 commit | **本次审核的 commit** | — | 锁定 commit / 未锁定 commit |
| 提交的分支或标签 | **你提交的分支或标签** | — | 提交 ref / 分支或标签 |
| 其他轮次的意见 | **其他轮次的意见** | — | 非当前意见 |
| 发布通道 | **发布通道** | channel | channel |
| 开源许可 | **开源许可** | license | 协议 / 开源协议 |
| 提交人 | **作者** | author | 投稿者 / 作者 |
| 投稿详情弹窗 | **投稿详情** | — | 申请工作台 / 申请详情 / 插件投稿审核工作台 |
| 加载中 | **正在加载…** | Loading… | 四种写法 |

中英不必逐字对应，各自读起来自然优先：`Revision N` 对英语开发者是常用词，保留；中文用「第 N 稿」，与已有的「投稿 / 审稿」同源，且不与已发布插件的 `v1.2.3` 撞词。

**具体动作**

1. 按术语表替换 `zh-CN/submission.json` 与 `MyPlugins` / `SubmissionDetailWorkspace` 里的对应文案；页面标题「我的插件申请」→「我的插件投稿」，tab「审核申请」→「审核中的投稿」。
2. 删掉向开发者解释系统哲学的三句：`machinesProvideEvidenceAndDoNotReplaceHuman`、`usedForTracingAndTroubleshootingWithoutPretendingTo`、`structuredReviewCommentsNotMixedWithSystemLogs`。
3. **把拼接式碎片 key 合成完整句子，改用插值。** 至少覆盖断点中列出的 6 个片段 key。这会改变 key 集合，因此 `zh-CN` 与 `en-US` 必须同步增删（`tools/verify-i18n.mjs` 校验两侧键集对等与插值变量一致）。
4. 清掉文案值里被吃进去的 JSX 缩进与换行。
5. 省略号统一为 `…`；加载态统一为「正在加载…」。
6. 同步审计 `review.json` 的 `submissionReviewPresentation` 命名空间——`presentSubmissionReviewProgress` / `diagnosticGuidance()` 的 16 条诊断指引是直接展示给作者的状态卡与下一步文案，属开发者侧可见范围，按同一术语表校订。
7. 管理员侧（`admin.json`）如出现术语表里的同一概念，一并替换，避免两侧再次分叉。这是低成本的一致性保障，不扩展为管理员侧文案全量校订。

与第 3 节的关系：severity 与 target_area 的两侧统一已在改动 3 覆盖，此处不重复，术语表只登记结论。验证靠构建已有的硬编码文案检查与 `verify-i18n` 键集校验，不为文案改动新增自动化测试。

**待核实：** 通知的 `title` / `content` 在写库时即以 `DEFAULT_LOCALE` 渲染定型（`NotificationService._message()` 中 `tr(key, locale=DEFAULT_LOCALE)`），但同时存了 `title_key` / `content_key` / `params`。前端是否按当前语言重渲染尚未核实；若直接使用存库的 `title`，英文界面的开发者会收到默认语言通知，属本节范围。

### 8. 责任方与通知对齐

消除：通知 1。

两处修：

- `add_comment` / `set_comment_resolved` 的通知判断与 `_review_progress` 的责任方判断对齐。二者选一：要么任何未解决意见都通知作者（与 `next_actor=author` 一致），要么 `minor`/`nitpick` 不把 `next_actor` 切给作者（与不通知一致）。**推荐前者**——审核员既然写了意见就是希望作者看到，而且改动更小（只加通知，不动状态机判定）。新增通知复用既有 `blocking_comment` 模式但换 title/content key，不复用「blocking」这个命名。
- `update_comment` 补一条通知（意见内容已更新）。

涉及：`submission_review_service.py`、`review_notification_service.py`、后端 i18n。补一条后端用例覆盖「新增 minor 意见 → 作者收到通知」。

### 9. 关闭与替代补通知

消除：通知 2。

`concluded` 增加 `CANCELED` / `SUPERSEDED` 分支。注意区分责任方：作者自己撤回（`withdraw`）不该通知他自己——`_notify_author` 已有 `if submission.author_id == actor_id: return` 守卫，直接受益。`SUPERSEDED` 由作者提交新稿触发，同理会被守卫拦掉，所以实际只有审核员发起的关闭会真正发出通知。补一条后端用例覆盖「审核员关闭 → 通知；作者撤回 → 无通知」。

### 10. 通知深链到具体分区与意见

消除：通知 3 的可达性部分。

`_notify_author` 与 `automated_check_finished` 的 `target_url` 带上分区参数，按事件类型分流：检查失败 → `&section=checks`；意见相关 → `&section=feedback&finding={id}`；结论 → `&section=overview`。前端 `MyPlugins` 读取这两个新 query param 传给 `SubmissionDetailWorkspace` 作为初始分区与初始选中意见。

**用现有 `?submission=` 的 query param 机制扩展，不做路由化重构。** 完整路由页（`/my-plugins/submissions/:id/:section`）的额外收益只有分享链接与后退键，成本远高，移出本计划。

### 11. 等待可见性

消除：通知 3 的信息量部分。

管理员侧已有 `reviewSubmissionWaitLabel` 计算「已等待 N 天 M 小时」，作者侧看不到，只有「最后有效变化 <时间>」。在只有站内通知的前提下，作者回站那一眼必须说清四件事：现在什么状态、要不要我动手、我等了多久、正常要等多久。前两件已有（`presentSubmissionReviewProgress`），补后两件：

- 作者侧概览显示「已提交 N 天」（复用管理员侧同一计算，提取为共享函数）。
- 给出一个预期响应区间。**不引入统计计算**——用一句静态文案说明常规响应节奏即可，措辞需诚实（志愿者运营，不承诺 SLA）。

### 12. 驳回后的去路

消除：作者流程的终点断头。

现有文案 `thisIsAnOpinionRetainedInTheReview` 写着「该申请已经关闭，不能在这里继续提交 Revision；如需继续修改，请按最终结论准备后续申请。」——「准备后续申请」意味着回 `/upload` 从零重填仓库地址、名称、简介、分区、标签。最挫败的时刻配最差的流程。

补一个「基于这次投稿重新提交」入口，预填上一次的仓库地址、插件名、简介、分区、标签，只要求作者确认与更新 commit。

**此项需先核实**是否真的不存在该入口（由文案推断）。如已存在，本节改为「把入口暴露到驳回态的显眼位置」。另需核对 `_ensure_repository_available` 的「一个作者+一个仓库只能有一条未关闭投稿」约束——原投稿已关闭，新建不应冲突，但要在实现时确认。

---

## 数据与接口

### 模型（`app/models/conversation.py`）

照抄既有两个 surface 的**懒建链接表**先例（`_submission_link()` / `_plugin_link()`）：

```python
class ConversationKind(str, enum.Enum):
    ...
    REVIEW_FINDING = "review_finding"      # 新增


class ReviewFindingConversation(Base):
    __tablename__ = "review_finding_conversations"

    id = Column(Integer, primary_key=True)
    comment_id = Column(
        Integer,
        ForeignKey("plugin_review_comments.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True,
    )
    conversation_id = Column(
        Integer,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False, unique=True,
    )
    created_at = Column(DateTime, nullable=False, default=utc_now)

    comment = relationship("PluginReviewComment")
    conversation = relationship(
        "Conversation",
        back_populates="review_finding",
        cascade="all, delete-orphan",
        single_parent=True,
    )
```

`Conversation` 侧加 `review_finding = relationship(..., uselist=False)`，与既有三个并列。

**不动 `plugin_review_comments` 表结构，不加 `conversation_id` 列，不做回填迁移。** 既有 finding 就是「还没有线程」，第一次发言时懒建。`ConversationMessage` 不新增任何列。

### Service（`ConversationSurfaceService`，不新建类）

在既有类上加 `finding_thread()` / `add_finding_message()` + 私有 `_finding_link()`，与 `submission_thread` / `add_submission_message` / `_submission_link` 同构。终态只读复用既有 `SubmissionConversationReadOnlyError` 与 `_WRITABLE_SUBMISSION_STATUSES`；SQLite 写序列化复用 `_serialize_sqlite_write`；通知照抄 `add_once` 模式，新增 type `review_finding_conversation.message`，`target_url` 按收件人角色分化。

### 端点（`app/routers/conversation_surfaces.py`）

| 方法 | 路径 | 依赖 |
| --- | --- | --- |
| GET | `/admin/review/findings/{finding_id}/conversation` | `plugin:review` |
| POST | `/admin/review/findings/{finding_id}/conversation/messages` | `plugin:review` |
| GET | `/review/submissions/{submission_id}/findings/{finding_id}/conversation` | `require_verified_user` + 归属校验 |
| POST | `/review/submissions/{submission_id}/findings/{finding_id}/conversation/messages` | 同上 |

作者侧路径带 `submission_id`，除 `submission.author_id == actor.id` 外还校验 `finding.case.submission_id == submission_id`，不匹配返回 404。异常→HTTP 映射复用同文件既有分支。

finding schema（审核员侧 `ReviewComment`、作者侧 `SubmissionWorkspaceFeedbackItem`）各加一个 `thread: { conversation_id, message_count, last_message_at, can_reply } | null`，`message_count` 直接读 `Conversation.message_count`，列表用一次批量查询取，不做 N+1。

### 迁移

新 revision `20260816_0001_review_finding_conversations.py`，`down_revision = "20260815_0002"`。upgrade：建一张新表 + PostgreSQL 在 `autocommit_block()` 内 `ALTER TYPE conversationkind ADD VALUE IF NOT EXISTS 'REVIEW_FINDING'`（与 `20260815_0002` 同写法）；SQLite 的 `conversations.kind` 是 `VARCHAR(17)`，`REVIEW_FINDING` 为 14 字符，无需扩容（在迁移里写成注释）。downgrade 就是 drop table（PostgreSQL enum 值不回删，与 `20260815_0002` 一致）。SQLite 测试路径必须保持可用。

### i18n

新增文案（讨论按钮、Sheet 标题、编辑意见、归档详情入口、选中项不在此队列）必须同时进 `zh-CN` 与 `en-US`，沿用现有 `auto.*` key 风格，不改命名约定。severity 与 target_area 零新增 key。

---

## 测试

1. **授权矩阵**：审核员 / 作者 / 无关用户 × 读 / 写，各自预期状态码（含跨投稿 `(submission_id, finding_id)` 不匹配返回 404）。
2. **终态只读**：submission 进终态后发消息返回 409 且无数据变更；读取仍返回完整历史且 `can_reply=false`。

---

## 实施顺序

这是跨多轮 commit / 2–3 个 PR 的计划。顺序按「对开发者侧体验的实际增益」排，不按技术层：

1. **改动 8 + 9** —— 消除「系统认定该你动手却不通知你」的自相矛盾。改动最小，收益直接。
2. **改动 11** —— 在没有站外通知的现实下，回站那一眼的信息量是最大杠杆。
3. **改动 10** —— 通知能落到具体分区与具体意见。改动 1 的前置。
4. **改动 1** —— finding 对话。此时通知能直达那条意见。
5. **改动 12** —— 驳回后的去路。
6. **改动 7** —— 用语。其中**碎片 key 合并与 `evidence` 中英混排优先**（英文侧真的会坏）；`Revision → 第 N 稿` 收益最低、连带面最大（会牵动 `review.json` 数十处「本申请/原申请」与 e2e 断言），放最后。
7. **改动 3** —— severity 两侧同词。
8. **改动 2 / 4 / 5 / 6** —— 审核员侧。审核压力不大，随时捎带。

改动 4 应与改动 8 一起做，因为「审核员改写意见」与「作者被告知意见变了」是同一件事的两半。

## 不做的事

- 审批判定规则、状态机、队列责任方模型的任何改动。
- `author_disposition` 之类的作者标记字段；后端 `is_blocking` 字段。
- phase 驱动的中栏信息架构重排（只做「该我决策 / 不该我决策」两态）。
- 三栏断点重写与嵌套滚动改造——线程走 Sheet 后不再被本 spec gate，作为独立小 PR。
- 实时 WebSocket / SSE；Markdown；Emoji reaction；消息隐藏 / 恢复入口。
- 作者侧投稿弹窗改完整路由页——实质收益只有分享链接与后退键；通知深链已由改动 10 用现有 query param 解决。
- 硬编码深色 hex 的主题迁移——浅色主题今天靠 `index.css` 的 `.light [class~="bg-[#10101b]"]` 补丁能正常工作，对开发者体验零增益，属可维护性风险，不混进 UX 计划。
- 移动端导航形态改造——开发者不会在手机上修插件投稿，优先级过低。
- 站外通知（邮件 / webhook / 推送）——是通知洞三的唯一真正解法，但引入邮件是一整套（模板、退订、i18n、投递失败处理）。已确认放到最后考虑，本计划不含。
- i18n key 命名约定改革；与本术语表无关的 en-US 全量文案校订；管理员侧 `reviewPaginationPresentation` 的模板拼接 bug（独立小 PR）。
- 属性测试、多档响应式 Playwright spec、「门禁不受消息影响」的守卫测试。

## 实施约束

实现阶段从 `project/main` 新开分支，不基于已合并的 `feat/conversation-surfaces-v1`（当前 worktree HEAD `45a23c1e` 在该分支上）。不部署生产。
