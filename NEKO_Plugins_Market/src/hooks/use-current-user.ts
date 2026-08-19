import { useSyncExternalStore } from 'react';
import { getStoredAccessToken, getStoredCurrentUser } from '../services/auth-session.js';
import type { CurrentUser } from '../services/types.js';

let cachedSnapshot = '';
let cachedUser: CurrentUser | null = null;

function readCurrentUser(): CurrentUser | null {
  if (typeof window === 'undefined' || !getStoredAccessToken()) return null;
  const raw = getStoredCurrentUser() ?? '';
  if (raw === cachedSnapshot) return cachedUser;
  cachedSnapshot = raw;
  try {
    cachedUser = raw ? JSON.parse(raw) as CurrentUser : null;
  } catch {
    cachedUser = null;
  }
  return cachedUser;
}

function subscribe(onStoreChange: () => void) {
  const handleStorage = (event: StorageEvent) => {
    if (event.key === null || event.key === 'token' || event.key === 'currentUser') {
      onStoreChange();
    }
  };
  window.addEventListener('auth:changed', onStoreChange);
  window.addEventListener('auth:user-changed', onStoreChange);
  window.addEventListener('storage', handleStorage);
  return () => {
    window.removeEventListener('auth:changed', onStoreChange);
    window.removeEventListener('auth:user-changed', onStoreChange);
    window.removeEventListener('storage', handleStorage);
  };
}

export function useCurrentUser() {
  return useSyncExternalStore(subscribe, readCurrentUser, () => null);
}
