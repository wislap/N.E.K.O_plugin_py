import { useMemo } from 'react';
import type { CurrentUser } from '../../services/types.js';

export function resolvePluginDetailPermissions(
  currentUser: CurrentUser | null,
  pluginAuthorId: number | null,
) {
  return {
    canAuthorManage: currentUser !== null
      && pluginAuthorId !== null
      && currentUser.id === pluginAuthorId,
    isAdmin: currentUser?.permissions?.includes('plugin:manage') ?? false,
  };
}

export function usePluginDetailPermissions(pluginAuthorId: number | null) {
  const currentUser = useMemo<CurrentUser | null>(() => {
    try {
      const raw = localStorage.getItem('currentUser');
      return raw ? (JSON.parse(raw) as CurrentUser) : null;
    } catch {
      return null;
    }
  }, []);

  return resolvePluginDetailPermissions(currentUser, pluginAuthorId);
}
