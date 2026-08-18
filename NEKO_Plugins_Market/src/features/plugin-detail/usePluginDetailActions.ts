import { useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { copy } from '@/i18n';
import type { Plugin as MarketPlugin } from '@/types';
import type { PluginVersion } from '@/services/types';
import { pluginsApi } from '@/services/plugins';
import { meInstallsApi } from '@/services/meInstalls';
import { authRoute, currentMarketPath } from '@/services/oauth';
import { logError, reportError } from '@/lib/error-reporting';
import { invalidatePublicPluginProjections, publicCatalogKeys } from '@/services/public-catalog-queries';
export function usePluginDetailActions({
  id,
  plugin,
  latestVersion,
  installablePackageSha256,
}: {
  id?: string;
  plugin: MarketPlugin | null;
  latestVersion: PluginVersion | null;
  installablePackageSha256: string;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const [isTogglingLike, setIsTogglingLike] = useState(false);
  const [isDownloading, setIsDownloading] = useState(false);

  const handleDownload = async () => {
    if (!plugin || isDownloading) return;

    setIsDownloading(true);
    try {
      await pluginsApi.recordDownload(plugin.id);
      queryClient.setQueryData<Awaited<ReturnType<typeof pluginsApi.getDetailById>>>(
        publicCatalogKeys.detail(id ?? ''),
        (current) => current ? {
          raw: {
            ...current.raw,
            download_count: current.raw.download_count + 1,
          },
          plugin: {
            ...current.plugin,
            downloads: current.plugin.downloads + 1,
          },
        } : current,
      );
      void invalidatePublicPluginProjections(queryClient);
    } catch (error) {
      reportError(error, {
        title: copy("catalog:auto.pluginDetail.downloadCountRecordFailed"),
        severity: 'warn',
        userMessage: copy("catalog:auto.pluginDetail.theDownloadCannotBeStartedAtTheMoment"),
        context: { module: 'pluginDetail', action: 'recordDownload', pluginId: plugin.id },
      });
      return;
    } finally {
      setIsDownloading(false);
    }

    if (plugin.downloadUrl) {
      window.open(plugin.downloadUrl, '_blank', 'noopener,noreferrer');
    }
  };

  const recordInstall = async () => {
    if (!plugin || !latestVersion) return;

    try {
      await meInstallsApi.record({
        plugin_id: Number(plugin.id),
        version: latestVersion.version,
        channel: latestVersion.channel,
        package_sha256: installablePackageSha256,
        payload_hash: latestVersion.payload_hash || undefined,
        installed_plugin_id: plugin.slug,
        client_id: 'neko-web-bridge',
      });
    } catch (error) {
      logError(error, {
        title: copy("catalog:auto.pluginDetail.installationRecordSynchronizationFailed"),
        severity: 'warn',
        context: { module: 'pluginDetail', action: 'recordInstall', pluginId: plugin.id },
      });
    }
  };

  const toggleLike = async () => {
    if (!plugin || isTogglingLike) return;

    const token = localStorage.getItem('token');
    if (!token) {
      navigate(authRoute('login', currentMarketPath(location)));
      return;
    }

    const nextLiked = !plugin.likedByCurrentUser;
    const detailKey = publicCatalogKeys.detail(id ?? '');
    const previousDetail = queryClient.getQueryData<Awaited<ReturnType<typeof pluginsApi.getDetailById>>>(detailKey);
    const optimisticLikes = Math.max(0, plugin.likes + (nextLiked ? 1 : -1));

    setIsTogglingLike(true);
    await queryClient.cancelQueries({ queryKey: detailKey });
    queryClient.setQueryData<Awaited<ReturnType<typeof pluginsApi.getDetailById>>>(
      detailKey,
      (current) => current ? {
        raw: {
          ...current.raw,
          likes: optimisticLikes,
          liked_by_current_user: nextLiked,
        },
        plugin: {
          ...current.plugin,
          likes: optimisticLikes,
          likedByCurrentUser: nextLiked,
        },
      } : current,
    );

    try {
      const result = await pluginsApi.setLike(plugin.id, nextLiked);
      queryClient.setQueryData<Awaited<ReturnType<typeof pluginsApi.getDetailById>>>(
        detailKey,
        (current) => current ? {
          raw: {
            ...current.raw,
            likes: result.likes,
            liked_by_current_user: result.liked,
          },
          plugin: {
            ...current.plugin,
            likes: result.likes,
            likedByCurrentUser: result.liked,
          },
        } : current,
      );
      void invalidatePublicPluginProjections(queryClient);
    } catch (error) {
      if (previousDetail !== undefined) {
        queryClient.setQueryData(detailKey, previousDetail);
      }
      reportError(error, {
        title: nextLiked ? copy("catalog:auto.pluginDetail.failedToLike") : copy("catalog:auto.pluginDetail.failedToCancelLike"),
        userMessage: copy("catalog:auto.pluginDetail.theOperationFailedPleaseTryAgainLater"),
        context: { module: 'pluginDetail', action: 'toggleLike', pluginId: plugin.id, liked: nextLiked },
      });
    } finally {
      setIsTogglingLike(false);
    }
  };

  return {
    handleDownload,
    recordInstall,
    toggleLike,
    isDownloading,
    isTogglingLike,
  };
}
