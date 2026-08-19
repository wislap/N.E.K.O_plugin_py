import type { CurrentUser } from '../../services/types.js';
import { useCurrentUser } from '../../hooks/use-current-user.js';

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
  const currentUser = useCurrentUser();

  return resolvePluginDetailPermissions(currentUser, pluginAuthorId);
}
