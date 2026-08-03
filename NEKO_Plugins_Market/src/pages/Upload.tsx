import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  Send,
  Github,
  Info,
  CheckCircle,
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
import { zones } from '@/data';
import { submissionsApi, type RepositoryPreview } from '@/services/submissions';
import { authRoute, currentMarketPath } from '@/services/oauth';
import { isDebugAuthEnabled } from '@/lib/debug';
import { getErrorMessage, notifySuccess, reportError } from '@/lib/error-reporting';
import {
  duplicateSubmissionTarget,
  submissionPreparationCopy,
} from '@/lib/submission-review-presentation';
import {
  applyRepositoryPreview,
  repositoryPreviewSnapshotFields,
  repositoryWorkflowPresentation,
} from '@/lib/repository-preview-presentation';

const standardTags = [
  '游戏', '查询', '攻略', '辅助', '陪玩', '互动', '情感', '增强',
  '功能', '工具', '系统', '监控', '娱乐', '音乐', '视频', '笑话',
  '开发', '代码', 'API', 'AI', '图像', '生成', '翻译', '语言',
  '学习', '日程', '任务', '管理', '提醒', '天气', '统计', '数据',
];

export function Upload() {
  const location = useLocation();
  const navigate = useNavigate();
  const [githubUrl, setGithubUrl] = useState('');
  const [pluginName, setPluginName] = useState('');
  const [description, setDescription] = useState('');
  const [selectedZone, setSelectedZone] = useState('');
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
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

  const hasUploadAccess = isDebugAuthEnabled || Boolean(localStorage.getItem('token'));
  const trimmedGithubUrl = githubUrl.trim();
  const repoName = trimmedGithubUrl.match(/^https:\/\/github\.com\/[^/\s]+\/([^/\s?#]+)\/?$/i)?.[1] ?? '';
  const isGithubRepoUrl = /^https:\/\/github\.com\/[^/\s]+\/[^/\s?#]+\/?$/i.test(trimmedGithubUrl);
  const hasValidRepoName = repoName ? /^n\.e\.k\.o_plugin_[a-z_][a-z0-9_]*$/.test(repoName) : false;
  const repoPluginId = hasValidRepoName ? repoName.replace(/^n\.e\.k\.o_plugin_/, '') : '';
  const pluginSlug = repoPluginId || slugify(pluginName);

  useEffect(() => {
    if (!hasUploadAccess) {
      navigate(authRoute('login', currentMarketPath(location)), { replace: true });
    }
  }, [hasUploadAccess, location, navigate]);

  const handleTagToggle = (tag: string) => {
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
        `${getErrorMessage(error, '暂时无法读取仓库信息')}。你仍可手动填写并投稿。`,
      );
    } finally {
      if (requestId === previewRequestIdRef.current) {
        setIsPreviewing(false);
      }
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSubmitting(true);
    setErrorMessage('');
    setExistingSubmissionId(null);
    const previewSnapshot = repositoryPreview
      ? repositoryPreviewSnapshotFields(repositoryPreview)
      : null;

    try {
      const submission = await submissionsApi.createAndSubmit({
        plugin_name: pluginName.trim(),
        plugin_slug: pluginSlug,
        description: description.trim() || undefined,
        short_description: previewSnapshot?.short_description
          || description.trim().slice(0, 255)
          || undefined,
        repo_url: githubUrl.trim(),
        submitted_ref: previewSnapshot?.submitted_ref,
        resolved_commit: previewSnapshot?.resolved_commit,
        commit_url: previewSnapshot?.commit_url,
        license_name: previewSnapshot?.license_name,
        zone_slug: selectedZone,
        tags: selectedTags,
        metadata: {
          source: 'web_upload'
        }
      }, '用户从上传页提交申请');
      notifySuccess('审核申请已提交', {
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
          `${duplicate.message}。请在原申请中提交新的 commit，不要重复创建申请。`
        );
        setExistingSubmissionId(duplicate.submissionId);
        setIsSubmitting(false);
        return;
      }
      const message = getErrorMessage(error, '提交申请失败，请稍后重试');
      setErrorMessage(message);
      reportError(error, {
        title: '提交插件申请失败',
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
    selectedTags.length > 0;

  if (!hasUploadAccess) {
    return (
      <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
        <div className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8 text-center">
          <p className="text-slate-400 text-lg">正在确认登录状态...</p>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
      <div className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8">
        {/* Back Button */}
        <Link
          to="/plugins"
          className="inline-flex items-center text-slate-400 hover:text-white mb-6 transition-colors"
        >
          <ChevronLeft className="w-4 h-4 mr-1" />
          返回插件列表
        </Link>

        {/* Header */}
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-white mb-2">提交插件申请</h1>
          <p className="text-slate-400">
            提交 GitHub 仓库和插件信息，进入 N.E.K.O. 插件审核队列。
          </p>
        </div>

        {/* Info Card */}
        <div className="bg-blue-500/10 border border-blue-500/20 rounded-xl p-4 mb-8">
          <div className="flex items-start gap-3">
            <Info className="w-5 h-5 text-blue-400 mt-0.5" />
            <div>
              <h3 className="text-blue-400 font-medium mb-1">提交须知</h3>
              <ul className="text-sm text-slate-400 space-y-1">
                <li>• 插件必须是独立 GitHub 仓库，仓库名固定为 n.e.k.o_plugin_&lt;plugin_id&gt;</li>
                <li>• 推荐使用 neko-plugin init-repo &lt;plugin_id&gt; 生成仓库骨架</li>
                <li>• {submissionPreparationCopy.beforeReview}</li>
                <li>• {submissionPreparationCopy.afterApproval}</li>
                <li>• 审核员会围绕代码、命名、描述、仓库可信度留下意见</li>
                <li>• 你可以在“我的插件”里持续查看申请状态</li>
              </ul>
            </div>
          </div>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="space-y-8">
          {errorMessage && (
            <div className="bg-red-500/10 border border-red-500/20 rounded-xl p-4 text-red-300">
              {errorMessage}
              {existingSubmissionId && (
                <Link
                  to={`/my/plugins?submission=${existingSubmissionId}`}
                  className="mt-3 inline-flex rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90"
                >
                  打开已有申请并提交更新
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
                  GitHub 仓库
                </h3>
                <p className="text-sm text-slate-500">插件源代码仓库地址</p>
              </div>
            </div>
            <div className="space-y-4">
              <div>
                <Label htmlFor="github-url" className="text-slate-300">
                  仓库 URL <span className="text-red-500">*</span>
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
                    请输入 GitHub 仓库地址，仓库名需要符合 n.e.k.o_plugin_&lt;plugin_id&gt;，plugin_id 只能包含小写字母、数字和下划线，且不能以数字开头。
                  </p>
                )}
                {hasValidRepoName && (
                  <p className="mt-2 text-sm text-green-300">
                    仓库命名符合提交规则，对应 plugin_id: {repoPluginId}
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
                    {isPreviewing ? '正在读取...' : '读取仓库信息'}
                  </Button>
                  <span className="text-xs text-slate-500">
                    仅通过 GitHub API 读取元数据，不下载插件源码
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
                          <p className="text-sm font-medium text-white">仓库信息已读取</p>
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
                          查看 commit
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
                        已自动补充空白字段；你已经填写的内容不会被覆盖。
                      </p>
                    </div>
                  );
                })()}
                <div className="mt-4 rounded-xl border border-slate-800 bg-[#0F0F1A] p-4 text-sm text-slate-400">
                  <p className="mb-2 text-slate-300">推荐准备流程：</p>
                  <pre className="whitespace-pre-wrap font-mono text-xs leading-5 text-slate-300">
{`neko-plugin init-repo ${repoPluginId || '<plugin_id>'}
git remote add origin https://github.com/<owner>/n.e.k.o_plugin_${repoPluginId || '<plugin_id>'}
neko-plugin check --release .
git push origin main`}
                  </pre>
                </div>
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
                <h3 className="text-lg font-semibold text-white">插件信息</h3>
                <p className="text-sm text-slate-500">这些内容会生成本次审核申请快照</p>
              </div>
            </div>
            <div className="space-y-4">
              <div>
                <Label htmlFor="plugin-name" className="text-slate-300">
                  插件名称 <span className="text-red-500">*</span>
                </Label>
                <Input
                  id="plugin-name"
                  type="text"
                  placeholder="输入插件名称"
                  value={pluginName}
                  onChange={(e) => setPluginName(e.target.value)}
                  className="mt-2 bg-[#0F0F1A] border-slate-700 text-slate-200 placeholder:text-slate-600"
                  required
                />
                {pluginName.trim() && (
                  <p className="mt-2 text-sm text-slate-500">
                    市场 slug / plugin.toml id: {pluginSlug || '-'}
                  </p>
                )}
                {repoPluginId && slugify(pluginName) && slugify(pluginName) !== repoPluginId && (
                  <p className="mt-2 text-sm text-amber-400">
                    展示名称可与 slug 不同；安装与识别以仓库 plugin_id「{repoPluginId}」为准。
                  </p>
                )}
              </div>
              <div>
                <Label htmlFor="description" className="text-slate-300">
                  简介 <span className="text-slate-500">(可选)</span>
                </Label>
                <Textarea
                  id="description"
                  placeholder="简短描述插件的功能..."
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="mt-2 bg-[#0F0F1A] border-slate-700 text-slate-200 placeholder:text-slate-600 min-h-[100px]"
                />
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
                <h3 className="text-lg font-semibold text-white">分类与标签</h3>
                <p className="text-sm text-slate-500">帮助审核员和用户理解插件用途</p>
              </div>
            </div>
            <div className="space-y-4">
              <div>
                <Label htmlFor="zone" className="text-slate-300">
                  分区 <span className="text-red-500">*</span>
                </Label>
                <Select value={selectedZone} onValueChange={setSelectedZone}>
                  <SelectTrigger className="mt-2 bg-[#0F0F1A] border-slate-700 text-slate-200">
                    <SelectValue placeholder="选择分区" />
                  </SelectTrigger>
                  <SelectContent className="bg-[#1A1A2E] border-slate-700">
                    {zones.map((zone) => (
                      <SelectItem
                        key={zone.id}
                        value={zone.id}
                        className="text-slate-200 focus:bg-primary/20 focus:text-white"
                      >
                        {zone.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div>
                <Label className="text-slate-300 mb-2 block">
                  标签 <span className="text-red-500">*</span>
                  <span className="text-slate-500 ml-1">(选择 1-5 个)</span>
                </Label>
                <div className="flex flex-wrap gap-2 mt-2">
                  {standardTags.map((tag) => (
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
                      {tag}
                    </button>
                  ))}
                </div>
                <p className="mt-2 text-sm text-slate-500">
                  已选择 {selectedTags.length}/5
                </p>
              </div>
            </div>
          </div>

          {/* Submit */}
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-slate-500">
              <AlertCircle className="w-4 h-4" />
              <span className="text-sm">提交后会创建一条可追踪的审核申请</span>
            </div>
            <Button
              type="submit"
              disabled={!isFormValid || isSubmitting}
              className="bg-gradient-to-r from-primary to-accent hover:opacity-95 text-primary-foreground px-8 py-6 text-lg disabled:opacity-50"
            >
              {isSubmitting ? (
                <>
                  <div className="w-5 h-5 border-2 border-white/30 border-t-white rounded-full animate-spin mr-2" />
                  提交中...
                </>
              ) : (
                <>
                  <Send className="w-5 h-5 mr-2" />
                  提交审核申请
                </>
              )}
            </Button>
          </div>
        </form>

        {/* Requirements */}
        <Separator className="my-12 bg-slate-800/50" />

        <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
          <div>
            <h3 className="text-lg font-semibold text-white mb-4">
              申请前检查
            </h3>
            <ul className="space-y-2 text-slate-400">
              <li className="flex items-start gap-2">
                <CheckCircle className="w-4 h-4 text-green-500 mt-1" />
                <span>仓库名是 n.e.k.o_plugin_&lt;plugin_id&gt;，plugin.toml 中的 id 与后缀一致</span>
              </li>
              <li className="flex items-start gap-2">
                <CheckCircle className="w-4 h-4 text-green-500 mt-1" />
                <span>根目录包含 plugin.toml、README.md、pyproject.toml 和测试文件</span>
              </li>
              <li className="flex items-start gap-2">
                <CheckCircle className="w-4 h-4 text-green-500 mt-1" />
                <span>建议本地运行 neko-plugin check --release；标准 Verify CI 可提供增强验证，但不是投稿前提</span>
              </li>
              <li className="flex items-start gap-2">
                <CheckCircle className="w-4 h-4 text-green-500 mt-1" />
                <span>先提交 commit 审核；审核通过前不需要创建 v* tag 或 Release asset</span>
              </li>
            </ul>
          </div>
          <div>
            <h3 className="text-lg font-semibold text-white mb-4">
              审核流程
            </h3>
            <ul className="space-y-2 text-slate-400">
              <li className="flex items-start gap-2">
                <span className="w-6 h-6 rounded-full bg-primary text-primary-foreground text-xs flex items-center justify-center mt-0.5">
                  1
                </span>
                <span>创建审核申请</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="w-6 h-6 rounded-full bg-primary text-primary-foreground text-xs flex items-center justify-center mt-0.5">
                  2
                </span>
                <span>Market 读取当前 commit 的仓库验证状态；未接入标准 Verify CI 时会降级为人工审核</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="w-6 h-6 rounded-full bg-primary text-primary-foreground text-xs flex items-center justify-center mt-0.5">
                  3
                </span>
                <span>有可信 GitHub Actions 证据时进入增强审核；否则审核员按降级流程人工核对</span>
              </li>
              <li className="flex items-start gap-2">
                <span className="w-6 h-6 rounded-full bg-primary text-primary-foreground text-xs flex items-center justify-center mt-0.5">
                  4
                </span>
                <span>通过后推送 v* tag，由 market-release 生成 .neko-plugin，再填写 Release URL 发布</span>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </main>
  );
}
