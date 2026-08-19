import { copy, type TranslationKey } from "../i18n/index.js";
import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  Send,
  Github,
  Info,
  AlertCircle,
  LoaderCircle,
  ChevronLeft,
  Folder,
  FileText,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Separator } from '@/components/ui/separator';
import { Checkbox } from '@/components/ui/checkbox';
import { zones } from '@/data';
import { submissionsApi, type RepositoryPreview } from '@/services/submissions';
import { authRoute, currentMarketPath } from '@/services/oauth';
import { isMarketSessionChangeStorageKey } from '@/services/auth-session';
import { isDebugAuthEnabled } from '@/lib/debug';
import {
  getErrorMessage,
  logError,
  notifySuccess,
  reportError,
} from '@/lib/error-reporting';
import {
  parseResubmitSourceId,
  resubmitPrefill,
  type ResubmitPrefill,
} from '@/lib/submission-resubmit';
import {
  duplicateSubmissionTarget,
  submissionPreparationCopy,
} from '@/lib/submission-review-presentation';
import {
  applyRepositoryPreview,
  repositoryPreviewSnapshotFields,
  repositoryWorkflowPresentation,
} from '@/lib/repository-preview-presentation';
import { localizedZone } from '@/i18n/taxonomy';
import { isGitHubRepositoryIconUrl } from '@/lib/github-repository-icon';

const standardTagKeys = [
  "submission:auto.upload.game", "submission:auto.upload.query", "submission:auto.upload.strategy", "submission:auto.upload.auxiliary", "submission:auto.upload.playWith", "submission:auto.upload.interactive", "submission:auto.upload.emotion", "submission:auto.upload.enhance",
  "submission:auto.upload.function", "submission:auto.upload.tool", "submission:auto.upload.system", "submission:auto.upload.monitor", "submission:auto.upload.entertainment", "submission:auto.upload.music", "submission:auto.upload.video", "submission:auto.upload.joke",
  "submission:auto.upload.develop", "submission:auto.submissionDetailWorkspace.code", "submission:auto.upload.api", "submission:auto.upload.ai", "submission:auto.upload.image", "submission:auto.upload.generate", "submission:auto.upload.translate", "submission:auto.upload.language",
  "submission:auto.upload.study", "submission:auto.upload.schedule", "submission:auto.upload.task", "submission:auto.upload.manage", "submission:auto.upload.remind", "submission:auto.upload.weather", "submission:auto.upload.statistics", "submission:auto.upload.data",
] satisfies TranslationKey[];

/**
 * 标签入库时存的是 zh-CN 文案（提交时 `copy(tag, { lng: "zh-CN" })`），所以基于
 * 上一次投稿回填标签要按文案反查标签项。
 */
function standardTagKeyByLabel(): ReadonlyMap<string, TranslationKey> {
  const byLabel = new Map<string, TranslationKey>();
  for (const tag of standardTagKeys) {
    byLabel.set(copy(tag, { lng: 'zh-CN' }), tag);
  }
  return byLabel;
}

export function Upload() {
  const location = useLocation();
  const navigate = useNavigate();
  const [hasUploadAccess, setHasUploadAccess] = useState(
    () => isDebugAuthEnabled || Boolean(localStorage.getItem('token')),
  );
  /**
   * `/upload?from=<submissionId>` 是「基于这次投稿重新提交」的入口（R13.5）。取值
   * 非正整数一律当作没带这个参数，退化成普通的空白上传页。
   */
  const resubmitSourceId = parseResubmitSourceId(
    new URLSearchParams(location.search).get('from'),
  );

  useEffect(() => {
    const syncUploadAccess = () => {
      setHasUploadAccess(
        isDebugAuthEnabled || Boolean(localStorage.getItem('token')),
      );
    };
    const syncStoredSession = (event: StorageEvent) => {
      if (isMarketSessionChangeStorageKey(event.key)) {
        syncUploadAccess();
      }
    };

    window.addEventListener('auth:changed', syncUploadAccess);
    window.addEventListener('storage', syncStoredSession);
    return () => {
      window.removeEventListener('auth:changed', syncUploadAccess);
      window.removeEventListener('storage', syncStoredSession);
    };
  }, []);

  useEffect(() => {
    if (!hasUploadAccess) {
      navigate(authRoute('login', currentMarketPath(location)), { replace: true });
    }
  }, [hasUploadAccess, location, navigate]);

  if (!hasUploadAccess) {
    return (
      <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
        <div className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8 text-center">
          <p className="text-slate-400 text-lg">{copy("submission:auto.upload.confirmingLoginStatus")}</p>
        </div>
      </main>
    );
  }

  /**
   * 表单初值必须在挂载时就位——预填内容要异步取回来，所以先由这道门把数据取齐，
   * 再挂载表单，而不是在 effect 里 setState 回填已经挂载的表单。`key` 让 `from`
   * 变化时重新取一次。
   */
  return (
    <ResubmitPrefillGate
      key={resubmitSourceId ?? 'blank'}
      sourceSubmissionId={resubmitSourceId}
    />
  );
}

/**
 * 取上一次投稿的内容。用的是既有的投稿详情端点，不新建后端端点。取不到、投稿不
 * 属于当前作者、投稿还没关闭、没有快照——全都退化成普通的空白上传页：预填是便
 * 利，缺了它上传页照样能用，不该把作者卡在这里。
 */
function ResubmitPrefillGate({
  sourceSubmissionId,
}: {
  sourceSubmissionId: number | null;
}) {
  const [isLoadingSource, setIsLoadingSource] = useState(sourceSubmissionId !== null);
  const [prefill, setPrefill] = useState<ResubmitPrefill<TranslationKey> | null>(null);

  useEffect(() => {
    if (sourceSubmissionId === null) return;
    let active = true;
    void (async () => {
      try {
        const detail = await submissionsApi.detail(sourceSubmissionId);
        if (!active) return;
        setPrefill(
          resubmitPrefill(detail, {
            knownZoneSlugs: zones.map((zone) => zone.id),
            tagKeyByLabel: standardTagKeyByLabel(),
          }),
        );
      } catch (error) {
        if (!active) return;
        logError(error, {
          severity: 'warn',
          context: {
            module: 'upload',
            action: 'resubmitPrefill',
            sourceSubmissionId,
          },
        });
      } finally {
        if (active) setIsLoadingSource(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [sourceSubmissionId]);

  if (isLoadingSource) {
    return (
      <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
        <div className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8 text-center">
          <p className="text-slate-400 text-lg">
            {copy("submission:auto.upload.loadingThePreviousSubmission")}
          </p>
        </div>
      </main>
    );
  }

  return <UploadForm prefill={prefill} />;
}

function UploadForm({ prefill }: { prefill: ResubmitPrefill<TranslationKey> | null }) {
  const preparationCopy = submissionPreparationCopy();
  const navigate = useNavigate();
  const [githubUrl, setGithubUrl] = useState(prefill?.githubUrl ?? '');
  const [pluginName, setPluginName] = useState(prefill?.pluginName ?? '');
  const [description, setDescription] = useState(prefill?.description ?? '');
  const [iconUrl, setIconUrl] = useState(prefill?.iconUrl ?? '');
  const [selectedZone, setSelectedZone] = useState(prefill?.zoneSlug ?? '');
  const [selectedTags, setSelectedTags] = useState<TranslationKey[]>(prefill?.tagKeys ?? []);
  /**
   * 预填是便利，不是替作者背书：上一份被驳回可能正是因为简介或分区不对，所以
   * 未确认前提交不可用（R13.6）。没有预填时无需确认。
   */
  const [isPrefillConfirmed, setIsPrefillConfirmed] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');
  const [existingSubmissionId, setExistingSubmissionId] = useState<number | null>(null);
  const [repositoryPreview, setRepositoryPreview] = useState<RepositoryPreview | null>(null);
  const [previewError, setPreviewError] = useState('');
  const [isPreviewing, setIsPreviewing] = useState(false);
  const previewRequestIdRef = useRef(0);

  const slugify = (value: string) =>
    value
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9\u4e00-\u9fa5]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 100);

  const trimmedGithubUrl = githubUrl.trim();
  const repoName = trimmedGithubUrl.match(/^https:\/\/github\.com\/[^/\s]+\/([^/\s?#]+)\/?$/i)?.[1] ?? '';
  const isGithubRepoUrl = /^https:\/\/github\.com\/[^/\s]+\/[^/\s?#]+\/?$/i.test(trimmedGithubUrl);
  const hasValidRepoName = repoName ? /^n\.e\.k\.o_plugin_[a-z_][a-z0-9_]*$/.test(repoName) : false;
  const repoPluginId = hasValidRepoName ? repoName.replace(/^n\.e\.k\.o_plugin_/, '') : '';
  const pluginSlug = repoPluginId || slugify(pluginName);
  const trimmedIconUrl = iconUrl.trim();
  const hasValidIconUrl = !trimmedIconUrl || isGitHubRepositoryIconUrl(trimmedIconUrl, trimmedGithubUrl);

  const handleTagToggle = (tag: TranslationKey) => {
    setSelectedTags((prev) =>
      prev.includes(tag)
        ? prev.filter((t) => t !== tag)
        : prev.length >= 5
          ? prev
          : [...prev, tag]
    );
  };

  const handleGithubUrlChange = (value: string) => {
    previewRequestIdRef.current += 1;
    setGithubUrl(value);
    setRepositoryPreview(null);
    setPreviewError('');
    setIsPreviewing(false);
  };

  const handleRepositoryPreview = async () => {
    const requestId = previewRequestIdRef.current + 1;
    previewRequestIdRef.current = requestId;
    setIsPreviewing(true);
    setPreviewError('');
    try {
      const preview = await submissionsApi.repositoryPreview(trimmedGithubUrl);
      if (requestId !== previewRequestIdRef.current) return;
      const nextFields = applyRepositoryPreview(
        { pluginName, description },
        preview,
      );
      setPluginName(nextFields.pluginName);
      setDescription(nextFields.description);
      setRepositoryPreview(preview);
    } catch (error) {
      if (requestId !== previewRequestIdRef.current) return;
      setRepositoryPreview(null);
      setPreviewError(
        copy("submission:auto.upload.valueYouCanStillFillItOutAnd", { value1: getErrorMessage(error, copy("submission:auto.upload.repositoryReadUnavailable")) }),
      );
    } finally {
      if (requestId === previewRequestIdRef.current) {
        setIsPreviewing(false);
      }
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const previewSnapshot = repositoryPreview
      ? repositoryPreviewSnapshotFields(repositoryPreview)
      : null;
    /**
     * 重新投稿的全部意义就是换一个新 commit，所以 commit 没读到时不创建投稿，只
     * 给提示——已预填与已确认的内容一律保留（R13.7）。
     */
    if (prefill && !previewSnapshot?.resolved_commit) {
      setExistingSubmissionId(null);
      setErrorMessage(
        copy("submission:auto.upload.readTheRepositoryInformationFirstSoThisSubmission"),
      );
      return;
    }
    setIsSubmitting(true);
    setErrorMessage('');
    setExistingSubmissionId(null);

    try {
      const submission = await submissionsApi.createAndSubmit({
        plugin_name: pluginName.trim(),
        plugin_slug: pluginSlug,
        description: description.trim() || undefined,
        short_description: previewSnapshot?.short_description
          || description.trim().slice(0, 255)
          || undefined,
        icon_url: trimmedIconUrl || undefined,
        repo_url: githubUrl.trim(),
        submitted_ref: previewSnapshot?.submitted_ref,
        resolved_commit: previewSnapshot?.resolved_commit,
        commit_url: previewSnapshot?.commit_url,
        license_name: previewSnapshot?.license_name,
        zone_slug: selectedZone,
        tags: selectedTags.map((tag) => copy(tag, { lng: "zh-CN" })),
        metadata: {
          source: 'web_upload'
        }
      }, copy("submission:auto.upload.userSubmitsApplicationFromUploadPage"));
      notifySuccess(copy("submission:auto.upload.reviewApplicationHasBeenSubmitted"), {
        context: {
          module: 'upload',
          action: 'createSubmission',
          pluginName: pluginName.trim(),
          repoUrl: githubUrl.trim()
        }
      });
      navigate(`/my/plugins?submission=${submission.id}`, { replace: true });
    } catch (error) {
      const duplicate = duplicateSubmissionTarget(error);
      if (duplicate) {
        setErrorMessage(
          copy("submission:auto.upload.valuePleaseSubmitANewCommitInThe", { value1: duplicate.message })
        );
        setExistingSubmissionId(duplicate.submissionId);
        setIsSubmitting(false);
        return;
      }
      const message = getErrorMessage(error, copy("submission:auto.upload.failedToSubmitApplicationPleaseTryAgainLater"));
      setErrorMessage(message);
      reportError(error, {
        title: copy("submission:auto.upload.failedToSubmitPlugInApplication"),
        context: {
          module: 'upload',
          action: 'createSubmission',
          pluginName: pluginName.trim(),
          repoUrl: githubUrl.trim(),
          zoneSlug: selectedZone,
          tagCount: selectedTags.length
        }
      });
    } finally {
      setIsSubmitting(false);
    }
  };

  const isFormValid =
    isGithubRepoUrl &&
    hasValidRepoName &&
    pluginName.trim() &&
    selectedZone &&
    selectedTags.length > 0 &&
    hasValidIconUrl &&
    (!prefill || isPrefillConfirmed);

  return (
    <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
      <div className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8">
        {/* Back Button */}
        <Link
          to="/plugins"
          className="inline-flex items-center text-slate-400 hover:text-white mb-6 transition-colors"
        >
          <ChevronLeft className="w-4 h-4 mr-1" />
          {copy("submission:auto.upload.returnToPluginList")}
        </Link>

        {/* Header */}
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-white mb-2">{copy("submission:auto.upload.submitAPlugInRequest")}</h1>
          <p className="text-slate-400">
            {copy("submission:auto.upload.fillInTheGithubWarehouseAddressAndDisplay")}
          </p>
        </div>

        {/* Info Card */}
        <div className="bg-blue-500/10 border border-blue-500/20 rounded-xl p-4 mb-8">
          <div className="flex items-start gap-3">
            <Info className="w-5 h-5 text-blue-400 mt-0.5" />
            <div className="min-w-0">
              <h3 className="text-blue-300 font-medium mb-1">{copy("submission:auto.upload.preparationBeforeSubmission")}</h3>
              <p className="text-sm leading-6 text-slate-300">
                {preparationCopy.intro}
              </p>
              <ul className="mt-3 space-y-1 text-sm text-slate-400">
                {preparationCopy.requirements.map((requirement) => (
                  <li key={requirement}>• {requirement}</li>
                ))}
              </ul>
              <p className="mt-3 text-sm text-slate-300">
                {preparationCopy.localCheck}
              </p>
              <div className="mt-3 rounded-lg border border-blue-400/15 bg-[#0F0F1A]/60 px-3 py-2 text-xs text-slate-400">
                <p>{copy("submission:auto.upload.creatingAPluginRepositoryForTheFirstTime")}</p>
                <code className="mt-1 block break-all font-mono text-slate-200">
                  uv run neko-plugin init-repo &lt;plugin_id&gt;
                </code>
              </div>
            </div>
          </div>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="space-y-8">
          {prefill && (
            <div className="rounded-2xl border border-primary/30 bg-primary/5 p-6">
              <h3 className="text-lg font-semibold text-white">
                {copy("submission:auto.upload.resubmitBasedOnTheClosedSubmission")}
              </h3>
              <p className="mt-2 text-sm leading-6 text-slate-300">
                {copy("submission:auto.upload.theRepositoryUrlPluginNameIntroductionZoneAndTags", {
                  value1: prefill.sourceSubmissionId,
                })}
              </p>
              <div className="mt-4 flex items-start gap-3">
                <Checkbox
                  id="resubmit-confirm"
                  checked={isPrefillConfirmed}
                  onCheckedChange={(checked) => setIsPrefillConfirmed(checked === true)}
                  className="mt-0.5 border-slate-600"
                />
                <div className="min-w-0">
                  <Label htmlFor="resubmit-confirm" className="text-slate-200">
                    {copy("submission:auto.upload.iHaveCheckedTheCarriedOverDetails")}
                  </Label>
                  <p className="mt-1 text-xs leading-5 text-slate-400">
                    {copy("submission:auto.upload.submissionStaysUnavailableUntilYouConfirm")}
                  </p>
                </div>
              </div>
            </div>
          )}

          {errorMessage && (
            <div className="bg-red-500/10 border border-red-500/20 rounded-xl p-4 text-red-300">
              {errorMessage}
              {existingSubmissionId && (
                <Link
                  to={`/my/plugins?submission=${existingSubmissionId}`}
                  className="mt-3 inline-flex rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90"
                >
                  {copy("submission:auto.upload.openAnExistingApplicationAndSubmitUpdates")}
                </Link>
              )}
            </div>
          )}

          {/* GitHub Repository */}
          <div className="bg-[#1A1A2E] border border-slate-800/50 rounded-2xl p-6">
            <div className="flex items-center gap-3 mb-4">
              <div className="w-10 h-10 rounded-xl bg-primary/20 flex items-center justify-center">
                <Github className="w-5 h-5 text-primary" />
              </div>
              <div>
                <h3 className="text-lg font-semibold text-white">
                  {copy("submission:auto.upload.githubRepository")}
                </h3>
                <p className="text-sm text-slate-500">{copy("submission:auto.upload.plugInSourceCodeWarehouseAddress")}</p>
              </div>
            </div>
            <div className="space-y-4">
              <div>
                <Label htmlFor="github-url" className="text-slate-300">
                  {copy("submission:auto.upload.warehouseUrl")} <span className="text-red-500">*</span>
                </Label>
                <Input
                  id="github-url"
                  type="url"
                  placeholder="https://github.com/username/n.e.k.o_plugin_demo"
                  value={githubUrl}
                  onChange={(e) => handleGithubUrlChange(e.target.value)}
                  className="mt-2 bg-[#0F0F1A] border-slate-700 text-slate-200 placeholder:text-slate-600"
                  required
                />
                {trimmedGithubUrl && (!isGithubRepoUrl || !hasValidRepoName) && (
                  <p className="mt-2 text-sm text-red-300">
                    {copy("submission:auto.upload.pleaseEnterTheGithubWarehouseAddressTheWarehouse")}
                  </p>
                )}
                {hasValidRepoName && (
                  <p className="mt-2 text-sm text-green-300">
                    {copy("submission:auto.upload.theWarehouseNamingCompliesWithTheSubmissionRules")} {repoPluginId}
                  </p>
                )}
                <div className="mt-4 flex flex-wrap items-center gap-3">
                  <Button
                    type="button"
                    variant="outline"
                    disabled={!isGithubRepoUrl || !hasValidRepoName || isPreviewing}
                    onClick={handleRepositoryPreview}
                    className="border-slate-700 bg-[#0F0F1A] text-slate-200 hover:bg-slate-800 hover:text-white"
                  >
                    {isPreviewing ? (
                      <LoaderCircle className="mr-2 h-4 w-4 animate-spin" />
                    ) : (
                      <Github className="mr-2 h-4 w-4" />
                    )}
                    {isPreviewing ? copy("submission:auto.upload.reading") : copy("submission:auto.upload.readWarehouseInformation")}
                  </Button>
                  <span className="text-xs text-slate-500">
                    {copy("submission:auto.upload.readTheInformationRequiredForSubmissionThroughThe")}
                  </span>
                </div>
                {previewError && (
                  <div className="mt-3 rounded-lg border border-amber-500/20 bg-amber-500/10 p-3 text-sm text-amber-200">
                    {previewError}
                  </div>
                )}
                {repositoryPreview && (() => {
                  const workflow = repositoryWorkflowPresentation(repositoryPreview.workflow_status);
                  const toneClass = workflow.tone === 'success'
                    ? 'border-green-500/20 bg-green-500/10 text-green-200'
                    : workflow.tone === 'warning'
                      ? 'border-amber-500/20 bg-amber-500/10 text-amber-200'
                      : 'border-slate-700 bg-slate-900/60 text-slate-300';
                  return (
                    <div className="mt-4 space-y-3 rounded-xl border border-slate-700 bg-[#0F0F1A] p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <p className="text-sm font-medium text-white">{copy("submission:auto.upload.warehouseInformationHasBeenRead")}</p>
                          <p className="mt-1 text-xs text-slate-500">
                            {repositoryPreview.submitted_ref} · commit {repositoryPreview.resolved_commit.slice(0, 7)}
                            {repositoryPreview.license_name ? ` · ${repositoryPreview.license_name}` : ''}
                          </p>
                        </div>
                        <a
                          href={repositoryPreview.commit_url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-xs text-primary hover:underline"
                        >
                          {copy("submission:auto.upload.viewCommit")}
                        </a>
                      </div>
                      <div className={`rounded-lg border p-3 text-sm ${toneClass}`}>
                        <p className="font-medium">{workflow.title}</p>
                        <p className="mt-1 opacity-80">{workflow.description}</p>
                      </div>
                      {repositoryPreview.warnings.length > 0 && (
                        <ul className="space-y-1 text-xs text-amber-300">
                          {repositoryPreview.warnings.map((warning) => (
                            <li key={warning}>• {warning}</li>
                          ))}
                        </ul>
                      )}
                      <p className="text-xs text-slate-500">
                        {copy("submission:auto.upload.blankFieldsAreAutomaticallyFilledInWhatYou")}
                      </p>
                    </div>
                  );
                })()}
              </div>
            </div>
          </div>

          {/* Plugin Info */}
          <div className="bg-[#1A1A2E] border border-slate-800/50 rounded-2xl p-6">
            <div className="flex items-center gap-3 mb-4">
              <div className="w-10 h-10 rounded-xl bg-primary/20 flex items-center justify-center">
                <FileText className="w-5 h-5 text-primary" />
              </div>
              <div>
                <h3 className="text-lg font-semibold text-white">{copy("submission:auto.upload.plugInInformation")}</h3>
                <p className="text-sm text-slate-500">{copy("submission:auto.upload.theseContentsWillBeDisplayedInThisReview")}</p>
              </div>
            </div>
            <div className="space-y-4">
              <div>
                <Label htmlFor="plugin-name" className="text-slate-300">
                  {copy("submission:auto.upload.pluginName")} <span className="text-red-500">*</span>
                </Label>
                <Input
                  id="plugin-name"
                  type="text"
                  placeholder={copy("submission:auto.upload.enterThePluginName")}
                  value={pluginName}
                  onChange={(e) => setPluginName(e.target.value)}
                  className="mt-2 bg-[#0F0F1A] border-slate-700 text-slate-200 placeholder:text-slate-600"
                  required
                />
                {pluginName.trim() && (
                  <p className="mt-2 text-sm text-slate-500">
                    {copy("submission:auto.upload.plugInId")}{pluginSlug || '-'}
                  </p>
                )}
                {repoPluginId && slugify(pluginName) && slugify(pluginName) !== repoPluginId && (
                  <p className="mt-2 text-sm text-amber-400">
                    {copy("submission:auto.upload.theDisplayNameCanBeDifferentFromThe")}{repoPluginId}」。
                  </p>
                )}
              </div>
              <div>
                <Label htmlFor="description" className="text-slate-300">
                  {copy("submission:auto.upload.introduction")} <span className="text-slate-500">{copy("submission:auto.upload.optional")}</span>
                </Label>
                <Textarea
                  id="description"
                  placeholder={copy("submission:auto.upload.brieflyDescribeWhatThePluginDoes")}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="mt-2 bg-[#0F0F1A] border-slate-700 text-slate-200 placeholder:text-slate-600 min-h-[100px]"
                />
              </div>
              <div>
                <Label htmlFor="plugin-icon-url" className="text-slate-300">
                  {copy("submission:auto.upload.pluginIcon")} <span className="text-slate-500">{copy("submission:auto.upload.optional")}</span>
                </Label>
                <Input
                  id="plugin-icon-url"
                  type="url"
                  placeholder="https://raw.githubusercontent.com/username/n.e.k.o_plugin_demo/main/assets/icon.png"
                  value={iconUrl}
                  onChange={(e) => setIconUrl(e.target.value)}
                  className="mt-2 bg-[#0F0F1A] border-slate-700 text-slate-200 placeholder:text-slate-600"
                />
                <p className="mt-2 text-sm text-slate-500">{copy("submission:auto.upload.pluginIconHint")}</p>
                {trimmedIconUrl && !hasValidIconUrl && (
                  <p className="mt-2 text-sm text-red-300">{copy("submission:auto.upload.pluginIconInvalid")}</p>
                )}
              </div>
            </div>
          </div>

          {/* Zone & Tags */}
          <div className="bg-[#1A1A2E] border border-slate-800/50 rounded-2xl p-6">
            <div className="flex items-center gap-3 mb-4">
              <div className="w-10 h-10 rounded-xl bg-amber-500/20 flex items-center justify-center">
                <Folder className="w-5 h-5 text-amber-400" />
              </div>
              <div>
                <h3 className="text-lg font-semibold text-white">{copy("submission:auto.upload.classificationAndTags")}</h3>
                <p className="text-sm text-slate-500">{copy("submission:auto.upload.helpAuditorsAndUsersUnderstandThePurposeOf")}</p>
              </div>
            </div>
            <div className="space-y-4">
              <div>
                <Label htmlFor="zone" className="text-slate-300">
                  {copy("submission:auto.upload.partition")} <span className="text-red-500">*</span>
                </Label>
                <Select value={selectedZone} onValueChange={setSelectedZone}>
                  <SelectTrigger className="mt-2 bg-[#0F0F1A] border-slate-700 text-slate-200">
                    <SelectValue placeholder={copy("submission:auto.upload.selectPartition")} />
                  </SelectTrigger>
                  <SelectContent className="bg-[#1A1A2E] border-slate-700">
                    {zones.map((zone) => (
                      <SelectItem
                        key={zone.id}
                        value={zone.id}
                        className="text-slate-200 focus:bg-primary/20 focus:text-white"
                      >
                        {localizedZone(zone).name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div>
                <Label className="text-slate-300 mb-2 block">
                  {copy("submission:auto.upload.label")} <span className="text-red-500">*</span>
                  <span className="text-slate-500 ml-1">{copy("submission:auto.upload.choose15")}</span>
                </Label>
                <div className="flex flex-wrap gap-2 mt-2">
                  {standardTagKeys.map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => handleTagToggle(tag)}
                      className={`px-3 py-1.5 rounded-lg text-sm transition-all ${
                        selectedTags.includes(tag)
                          ? 'bg-primary text-primary-foreground'
                          : 'bg-[#0F0F1A] text-slate-400 border border-slate-700 hover:border-primary/50 hover:text-slate-300'
                      }`}
                    >
                      {copy(tag)}
                    </button>
                  ))}
                </div>
                <p className="mt-2 text-sm text-slate-500">
                  {copy("submission:auto.upload.selected")} {selectedTags.length}/5
                </p>
              </div>
            </div>
          </div>

          {/* Submit */}
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2 text-slate-500 sm:items-center">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 sm:mt-0" />
              <span className="text-sm">{copy("submission:auto.upload.pleaseConfirmThatTheWarehouseInformationPlugIn")}</span>
            </div>
            <Button
              type="submit"
              disabled={!isFormValid || isSubmitting}
              className="w-full bg-gradient-to-r from-primary to-accent px-8 py-6 text-lg text-primary-foreground hover:opacity-95 disabled:opacity-50 sm:w-auto"
            >
              {isSubmitting ? (
                <>
                  <div className="w-5 h-5 border-2 border-white/30 border-t-white rounded-full animate-spin mr-2" />
                  {copy("submission:auto.upload.submitting")}
                </>
              ) : (
                <>
                  <Send className="w-5 h-5 mr-2" />
                  {copy("submission:auto.upload.submitReviewRequest")}
                </>
              )}
            </Button>
          </div>
        </form>

        {/* Review journey */}
        <Separator className="my-12 bg-slate-800/50" />

        <div className="rounded-2xl border border-slate-800/50 bg-[#1A1A2E] p-6">
          <h3 className="text-lg font-semibold text-white">{copy("submission:auto.upload.whatHappensAfterSubmission")}</h3>
          <p className="mt-1 text-sm leading-6 text-slate-400">
            {preparationCopy.afterSubmitIntro}
          </p>
          <ol className="mt-5 grid gap-3 md:grid-cols-2">
            {preparationCopy.afterSubmit.map((step, index) => (
              <li
                key={step.title}
                className="rounded-xl border border-slate-800 bg-[#0F0F1A]/55 p-4"
              >
                <div className="flex items-center gap-3">
                  <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary/20 text-xs font-semibold text-primary">
                    {index + 1}
                  </span>
                  <h4 className="text-sm font-medium text-slate-100">{step.title}</h4>
                </div>
                <p className="mt-2 pl-10 text-sm leading-5 text-slate-400">
                  {step.description}
                </p>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </main>
  );
}
