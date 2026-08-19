/**
 * 基于一份已关闭投稿重新投稿时的预填推导（R13.5 / R13.7）。
 *
 * 这里刻意只做纯计算：解析 `/upload?from=<submissionId>` 的取值，并把上一次投稿
 * 的快照折算成上传页五个输入项的初值。commit 与 ref **不在**预填范围内——重新
 * 投稿的意义就是换一个新 commit，带上旧 commit 会让作者一路点过去、提交一份与
 * 被驳回那次完全相同的东西。
 */

/** 上一次投稿的快照里被预填用到的字段（结构上兼容 `PluginSubmissionSnapshot`）。 */
export interface ResubmitSourceSnapshot {
  repo_url: string;
  plugin_name: string;
  description?: string | null;
  short_description?: string | null;
  icon_url?: string | null;
  zone_slug?: string | null;
  tags?: string[] | null;
}

/** 预填来源投稿（结构上兼容 `PluginSubmissionDetail`）。 */
export interface ResubmitSource {
  id: number;
  status: string;
  current_snapshot?: ResubmitSourceSnapshot | null;
}

export interface ResubmitPrefill<TagKey extends string = string> {
  sourceSubmissionId: number;
  githubUrl: string;
  pluginName: string;
  description: string;
  iconUrl: string;
  zoneSlug: string;
  tagKeys: TagKey[];
}

export interface ResubmitPrefillOptions<TagKey extends string> {
  /** 分区下拉里真实存在的取值；来源投稿的分区不在其中时留空，不塞脏值进表单。 */
  knownZoneSlugs: readonly string[];
  /** 标签入库时是 zh-CN 文案，回填需要按文案反查标签项。 */
  tagKeyByLabel: ReadonlyMap<string, TagKey>;
  /** 上传页最多允许选 5 个标签。 */
  maxTags?: number;
}

/** 上传页标签上限，与表单里的 `选择 1-5 个` 一致。 */
export const RESUBMIT_MAX_TAGS = 5;

/**
 * 解析 `/upload?from=` 的取值。只有正整数才可能是一份真实投稿；空串、非数字、
 * 小数、0 与负数都按「没带这个参数」处理，绝不把 `NaN` 送进请求。参数指向的
 * 投稿是否存在、是否属于当前作者、是否已关闭，由取详情那一步与
 * `resubmitPrefill` 判定。
 */
export function parseResubmitSourceId(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

/**
 * 把来源投稿折算成预填内容。返回 `null` 表示这份投稿不能作为重新投稿的来源，
 * 上传页应当退化成普通的空白上传页：
 *
 * - 投稿还没关闭：应当在原投稿里提交新 commit，而不是复制出一份新的；
 * - 没有快照或仓库地址：没有任何可预填的内容。
 */
export function resubmitPrefill<TagKey extends string>(
  source: ResubmitSource,
  options: ResubmitPrefillOptions<TagKey>,
): ResubmitPrefill<TagKey> | null {
  if (source.status !== "closed") return null;
  const snapshot = source.current_snapshot;
  if (!snapshot) return null;
  const githubUrl = snapshot.repo_url?.trim() ?? "";
  if (!githubUrl) return null;

  const maxTags = options.maxTags ?? RESUBMIT_MAX_TAGS;
  const tagKeys: TagKey[] = [];
  for (const tag of snapshot.tags ?? []) {
    if (tagKeys.length >= maxTags) break;
    const tagKey = options.tagKeyByLabel.get(tag.trim());
    if (tagKey && !tagKeys.includes(tagKey)) tagKeys.push(tagKey);
  }

  const zoneSlug = snapshot.zone_slug?.trim() ?? "";
  return {
    sourceSubmissionId: source.id,
    githubUrl,
    pluginName: snapshot.plugin_name?.trim() ?? "",
    description:
      snapshot.description?.trim() || snapshot.short_description?.trim() || "",
    iconUrl: snapshot.icon_url?.trim() ?? "",
    zoneSlug: options.knownZoneSlugs.includes(zoneSlug) ? zoneSlug : "",
    tagKeys,
  };
}
