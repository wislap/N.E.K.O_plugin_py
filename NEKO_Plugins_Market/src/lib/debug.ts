export const isDebugAuthEnabled = import.meta.env.VITE_DEBUG_AUTH === 'true';
export const debugAuthToken = import.meta.env.VITE_DEBUG_AUTH_TOKEN ?? '';
export const isDebugDataEnabled = import.meta.env.VITE_DEBUG_DATA === 'true';
