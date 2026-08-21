import { copy } from "../i18n/index.js";
import { useState, useEffect, useMemo } from 'react';
import { useParams, Link, useSearchParams } from 'react-router-dom';
import {
  Download,
  ThumbsUp,
  Github,
  Calendar,
  ExternalLink,
  ChevronLeft,
  Sparkles,
  Plug,
  Heart,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Avatar, AvatarImage, AvatarFallback } from '@/components/ui/avatar';

import { formatDate, formatNumber, getZoneById } from '@/lib/utils';
import type { RepositoryReadmeResponse } from '@/services/plugins';
import { nekoBridge } from '@/lib/neko-bridge';
import type { PluginVersion } from '@/services/types';
import { getErrorMessage, logError, notifySuccess, reportError } from '@/lib/error-reporting';
import { localizedTag, localizedZone } from '@/i18n/taxonomy';
import { useQuery } from '@tanstack/react-query';
import {
  publicPluginDetailQuery,
  publicPluginReadmeQuery,
} from '@/services/public-catalog-queries';
import { usePluginDetailActions } from '@/features/plugin-detail/usePluginDetailActions';
import { usePluginDetailPermissions } from '@/features/plugin-detail/usePluginDetailPermissions';
import { PluginDetailTabs } from '@/features/plugin-detail/PluginDetailTabs';

export function PluginDetail() {
  const { id } = useParams<{ id: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get('tab');
  const activeTab = ['readme', 'versions', 'ratings', 'reviews', 'issues'].includes(requestedTab ?? '')
    ? requestedTab ?? 'readme'
    : 'readme';
  const autoOpenPublish = searchParams.get('action') === 'publish';
  const [nekoOnline, setNekoOnline] = useState<boolean | null>(null);
  const [installStatus, setInstallStatus] = useState<'idle' | 'installing' | 'success' | 'error'>('idle');
  const [installMessage, setInstallMessage] = useState('');
  const detailQuery = useQuery({
    ...publicPluginDetailQuery(id ?? ''),
    enabled: Boolean(id),
  });
  const readmeQuery = useQuery({
    ...publicPluginReadmeQuery(id ?? ''),
    enabled: Boolean(id) && activeTab === 'readme',
  });
  const plugin = detailQuery.data?.plugin ?? null;
  const pluginAuthorId = detailQuery.data?.raw.author_id ?? null;
  const latestVersion = useMemo<PluginVersion | null>(() => {
    const rawVersion = detailQuery.data?.raw.latest_version;
    const rawPlugin = detailQuery.data?.raw;
    if (!rawVersion || !rawPlugin) return null;
    return {
      id: 0,
      plugin_id: rawPlugin.id,
      version: rawVersion.version,
      channel: rawVersion.channel,
      is_latest: true,
      yanked_at: null,
      yanked_reason: null,
      yanked_by: null,
      published_by: null,
      package_url: rawVersion.package_url,
      package_sha256: rawVersion.package_sha256,
      payload_hash: rawVersion.payload_hash,
      verification_status: rawVersion.verification_status,
      verification_summary: rawVersion.verification_summary,
      created_at: rawVersion.created_at,
    };
  }, [detailQuery.data]);
  const isLoading = Boolean(id) && detailQuery.isPending && plugin === null;
  const errorMessage = detailQuery.error
    ? getErrorMessage(detailQuery.error, copy("catalog:auto.pluginDetail.pluginDetailsLoadingFailed"))
    : '';
  const rawZone = plugin ? getZoneById(plugin.zone) : undefined;
  const zone = rawZone ? localizedZone(rawZone) : undefined;
  const installablePackageUrl = latestVersion?.package_url?.trim() || '';
  const installablePackageSha256 = latestVersion?.package_sha256?.trim() || '';
  const canInstallVerifiedPackage = Boolean(
    installablePackageUrl
      && /^[0-9a-fA-F]{64}$/.test(installablePackageSha256)
      && installablePackageSha256 !== '0'.repeat(64),
  );
  const repositoryReadme: RepositoryReadmeResponse | null = readmeQuery.data
    ?? (readmeQuery.error ? {
      availability: 'temporarily_unavailable',
      content: '',
      repository_url: null,
      source_ref: null,
    } : null);
  const isReadmeLoading = activeTab === 'readme' && id !== undefined && readmeQuery.isPending;
  const {
    handleDownload,
    recordInstall,
    toggleLike,
    isDownloading,
    isTogglingLike,
  } = usePluginDetailActions({
    id,
    plugin,
    latestVersion,
    installablePackageSha256,
  });

  const { canAuthorManage, isAdmin } = usePluginDetailPermissions(pluginAuthorId);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [id]);

  useEffect(() => {
    if (!detailQuery.error) return;
    reportError(detailQuery.error, {
      title: copy("catalog:auto.pluginDetail.pluginDetailsLoadingFailed"),
      context: {
        module: 'pluginDetail',
        action: 'load',
        pluginId: id,
      },
    });
  }, [detailQuery.error, id]);

  useEffect(() => {
    if (readmeQuery.error) {
      logError(readmeQuery.error, {
          title: copy("catalog:auto.pluginDetail.repositoryReadmeLoadingFailed"),
          severity: 'warn',
          context: {
            module: 'pluginDetail',
            action: 'loadRepositoryReadme',
            pluginId: id,
          },
      });
    }
  }, [id, readmeQuery.error]);

  if (isLoading) {
    return (
      <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 text-center">
          <p className="text-slate-400 text-lg">{copy("catalog:auto.pluginDetail.loadingPluginDetails")}</p>
        </div>
      </main>
    );
  }

  if (!plugin) {
    return (
      <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 text-center">
          <h1 className="text-2xl font-bold text-white mb-4">{copy("catalog:auto.pluginDetail.pluginNotFound")}</h1>
          <p className="text-slate-400 mb-6">{errorMessage || copy("catalog:auto.pluginDetail.thePluginDoesNotExistOrHasBeen")}</p>
          <Link to="/plugins">
            <Button className="bg-primary hover:bg-primary/90 text-primary-foreground">
              <ChevronLeft className="w-4 h-4 mr-2" />
              {copy("catalog:auto.authorProfile.returnToPluginList")}
            </Button>
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        {/* Back Button */}
        <Link
          to="/plugins"
          className="inline-flex items-center text-slate-400 hover:text-white mb-6 transition-colors"
        >
          <ChevronLeft className="w-4 h-4 mr-1" />
          {copy("catalog:auto.authorProfile.returnToPluginList")}
        </Link>

        {/* Header */}
        <div className="bg-[#1A1A2E] border border-slate-800/50 rounded-2xl p-6 md:p-8 mb-8">
          <div className="flex flex-col lg:flex-row gap-6">
            {/* Left: Plugin Info */}
            <div className="flex-1">
              <div className="flex items-center gap-3 mb-4">
                {plugin.isRecommended && (
                  <Badge className="bg-gradient-to-r from-amber-500 to-orange-500 text-white">
                    <Sparkles className="w-3 h-3 mr-1" />
                    {copy("catalog:auto.pluginCard.recommend")}
                  </Badge>
                )}
                <Badge
                  className="text-xs"
                  style={{
                    backgroundColor: `${zone?.color}20`,
                    color: zone?.color,
                  }}
                >
                  {zone?.name}
                </Badge>
                <span className="text-slate-500 text-sm font-mono">
                  {plugin.version ? `v${plugin.version}` : copy("catalog:auto.pluginDetail.notYetReleasedVersion")}
                </span>
              </div>

              <h1 className="text-3xl md:text-4xl font-bold text-white mb-4">
                {plugin.name}
              </h1>

              <p className="text-slate-400 text-lg mb-6">
                {plugin.description}
              </p>

              {/* Author */}
              <div className="flex items-center gap-3 mb-6">
                <Avatar className="w-10 h-10">
                  <AvatarImage
                    src={plugin.author.avatar}
                    alt={plugin.author.name}
                  />
                  <AvatarFallback className="bg-primary text-primary-foreground">
                    {plugin.author.name[0]}
                  </AvatarFallback>
                </Avatar>
                <div>
                  <div className="flex items-center gap-2">
                    {pluginAuthorId ? (
                      <Link
                        to={`/authors/${pluginAuthorId}`}
                        className="font-medium text-white hover:text-primary"
                      >
                        {plugin.author.name}
                      </Link>
                    ) : (
                      <span className="font-medium text-white">{plugin.author.name}</span>
                    )}
                    <a
                      href={plugin.author.github}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-slate-400 hover:text-white transition-colors"
                    >
                      <Github className="w-4 h-4" />
                    </a>
                  </div>
                  <div className="flex items-center gap-3 text-sm text-slate-500">
                    <span className="flex items-center gap-1">
                      <Calendar className="w-3 h-3" />
                      {copy("catalog:auto.pluginDetail.updatedOn")} {formatDate(plugin.updatedAt)}
                    </span>
                  </div>
                </div>
              </div>

              {/* Tags */}
              <div className="flex flex-wrap gap-2">
                {plugin.tags.map((tag) => (
                  <Badge
                    key={tag}
                    variant="secondary"
                    className="bg-slate-800/50 text-slate-400"
                  >
                    {localizedTag(tag)}
                  </Badge>
                ))}
              </div>
            </div>

            {/* Right: Stats & Actions */}
            <div className="lg:w-80 space-y-4">
              <div className="bg-[#0F0F1A] rounded-xl p-4">
                <div className="grid grid-cols-2 gap-4">
                  <div className="text-center">
                    <div className="flex items-center justify-center gap-1 text-primary mb-1">
                      <ThumbsUp className="w-5 h-5" />
                      <span className="text-2xl font-bold">
                        {formatNumber(plugin.likes)}
                      </span>
                    </div>
                    <span className="text-slate-500 text-sm">{copy("catalog:auto.pluginDetail.like")}</span>
                  </div>
                  <div className="text-center">
                    <div className="flex items-center justify-center gap-1 text-primary mb-1">
                      <Download className="w-5 h-5" />
                      <span className="text-2xl font-bold">
                        {formatNumber(plugin.downloads)}
                      </span>
                    </div>
                    <span className="text-slate-500 text-sm">{copy("catalog:auto.pluginDetail.downloads")}</span>
                  </div>
                </div>
              </div>

              <Button
                variant="outline"
                className={`w-full border-slate-700 py-6 ${
                  plugin.likedByCurrentUser
                    ? 'bg-primary/10 text-primary hover:bg-primary/15 hover:text-primary'
                    : 'text-slate-300 hover:bg-slate-800 hover:text-white'
                }`}
                onClick={toggleLike}
                disabled={isTogglingLike}
              >
                <Heart className={`w-5 h-5 mr-2 ${plugin.likedByCurrentUser ? 'fill-current' : ''}`} />
                {plugin.likedByCurrentUser ? copy("catalog:auto.pluginDetail.liked") : copy("catalog:auto.pluginDetail.like")}
              </Button>

              <Button
                className="w-full bg-gradient-to-r from-primary to-accent hover:opacity-95 text-primary-foreground py-6"
                onClick={async () => {
                  if (!plugin) return;

                  let clientOnline = nekoOnline;
                  if (clientOnline === null && nekoBridge.hasToken && canInstallVerifiedPackage) {
                    setInstallStatus('installing');
                    setInstallMessage(copy("catalog:auto.pluginDetail.installing"));
                    clientOnline = Boolean(await nekoBridge.probe());
                    setNekoOnline(clientOnline);
                    if (!clientOnline) setInstallStatus('idle');
                  }

                  if (clientOnline && nekoBridge.hasToken && canInstallVerifiedPackage) {
                    // 一键安装到本地 N.E.K.O
                    setInstallStatus('installing');
                    setInstallMessage(copy("catalog:auto.pluginDetail.installing"));
                    const taskId = await nekoBridge.install(
                      {
                        package_url: installablePackageUrl,
                        package_sha256: installablePackageSha256,
                        payload_hash: latestVersion?.payload_hash || undefined,
                        plugin_id: String(plugin.id),
                        expected_plugin_toml_id: plugin.slug,
                        version: latestVersion?.version || plugin.version,
                        channel: latestVersion?.channel,
                        published_at: latestVersion?.created_at,
                        mode: 'install',
                        on_conflict: 'rename',
                      },
                      (task) => {
                        setInstallMessage(task.message);
                        if (task.status === 'completed') {
                          setInstallStatus('success');
                          void recordInstall();
                          notifySuccess(copy("catalog:auto.pluginDetail.pluginInstalledToNeko"), {
                            context: { module: 'pluginDetail', action: 'nekoInstall' }
                          });
                        } else if (task.status === 'failed') {
                          setInstallStatus('error');
                          setInstallMessage(task.error || copy("catalog:auto.installButton.installationFailed"));
                        }
                      },
                    );
                    if (!taskId) {
                      // fallback 到 URI scheme / 下载
                      setInstallStatus('idle');
                      handleDownload();
                    }
                  } else if (!canInstallVerifiedPackage) {
                    setInstallStatus('error');
                    setInstallMessage(copy("catalog:auto.pluginDetail.thereIsCurrentlyNoVerifiedInstallationPackageVersion"));
                  } else {
                    // 没有连接 N.E.K.O，走原有下载逻辑
                    handleDownload();
                  }
                }}
                disabled={isDownloading || installStatus === 'installing' || !canInstallVerifiedPackage}
              >
                {installStatus === 'installing' ? (
                  <>
                    <Plug className="w-5 h-5 mr-2 animate-pulse" />
                    {installMessage || copy("catalog:auto.pluginDetail.installing2")}
                  </>
                ) : installStatus === 'success' ? (
                  <>
                    <Plug className="w-5 h-5 mr-2" />
                    {copy("catalog:auto.installButton.installed")}
                  </>
                ) : !canInstallVerifiedPackage ? (
                  <>
                    <Download className="w-5 h-5 mr-2" />
                    {copy("catalog:auto.pluginDetail.thereIsCurrentlyNoInstallationVersion")}
                  </>
                ) : nekoOnline ? (
                  <>
                    <Plug className="w-5 h-5 mr-2" />
                    {copy("catalog:auto.installButton.installIntoNeko")}
                  </>
                ) : (
                  <>
                    <Download className="w-5 h-5 mr-2" />
                    {isDownloading ? copy("catalog:auto.pluginDetail.recording") : copy("catalog:auto.pluginDetail.installPlugin")}
                  </>
                )}
              </Button>

              <div
                className={`flex h-4 items-center justify-center gap-2 text-xs text-slate-500 ${
                  nekoOnline === null ? 'invisible' : ''
                }`}
                aria-hidden={nekoOnline === null}
              >
                <span className={`w-2 h-2 rounded-full ${nekoOnline ? 'bg-green-500' : 'bg-slate-600'}`} />
                {nekoOnline
                  ? copy("catalog:auto.pluginDetail.nekoClientConnected")
                  : copy("catalog:auto.pluginDetail.nekoNotDetectedInstallationPackageWillBeDownloaded")}
              </div>

              <a
                href={plugin.githubRepo}
                target="_blank"
                rel="noopener noreferrer"
              >
                <Button
                  variant="outline"
                  className="w-full border-slate-700 text-slate-300 hover:bg-slate-800 hover:text-white py-6"
                >
                  <Github className="w-5 h-5 mr-2" />
                  {copy("catalog:auto.pluginDetail.viewSourceCode")}
                  <ExternalLink className="w-4 h-4 ml-2" />
                </Button>
              </a>
            </div>
          </div>
        </div>

        <PluginDetailTabs
          activeTab={activeTab}
          autoOpenPublish={autoOpenPublish}
          canAuthorManage={canAuthorManage}
          isAdmin={isAdmin}
          isReadmeLoading={isReadmeLoading}
          plugin={plugin}
          pluginId={Number(plugin.id)}
          readme={repositoryReadme}
          searchParams={searchParams}
          setSearchParams={setSearchParams}
        />
      </div>
    </main>
  );
}
