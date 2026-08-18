import { queryOptions, type QueryClient } from '@tanstack/react-query';

import { marketApi } from '@/services/market';
import { pluginsApi } from '@/services/plugins';
import { zonesApi } from '@/services/zones';
import type { PluginQuery } from '@/services/types';

export const publicCatalogKeys = {
  root: ['public-catalog'] as const,
  stats: () => [...publicCatalogKeys.root, 'stats'] as const,
  zones: () => [...publicCatalogKeys.root, 'zones'] as const,
  popular: (limit: number) => [...publicCatalogKeys.root, 'popular', limit] as const,
  newest: (limit: number) => [...publicCatalogKeys.root, 'newest', limit] as const,
  list: (query: PluginQuery) => [...publicCatalogKeys.root, 'list', query] as const,
  detail: (id: string) => [...publicCatalogKeys.root, 'detail', id] as const,
  readme: (id: string) => [...publicCatalogKeys.root, 'readme', id] as const,
};

export const publicStatsQuery = () => queryOptions({
  queryKey: publicCatalogKeys.stats(),
  queryFn: () => marketApi.getStats(),
  staleTime: 60_000,
});

export const publicZonesQuery = () => queryOptions({
  queryKey: publicCatalogKeys.zones(),
  queryFn: () => zonesApi.list(),
  staleTime: 5 * 60_000,
});

export const publicPopularQuery = (limit = 6) => queryOptions({
  queryKey: publicCatalogKeys.popular(limit),
  queryFn: ({ signal }) => pluginsApi.popular(limit, signal),
  staleTime: 60_000,
});

export const publicNewestQuery = (limit = 6) => queryOptions({
  queryKey: publicCatalogKeys.newest(limit),
  queryFn: ({ signal }) => pluginsApi.newest(limit, signal),
  staleTime: 60_000,
});

export const publicPluginListQuery = (query: PluginQuery) => queryOptions({
  queryKey: publicCatalogKeys.list(query),
  queryFn: ({ signal }) => pluginsApi.list(query, signal),
  staleTime: 60_000,
});

export function invalidatePublicPluginProjections(queryClient: QueryClient) {
  return Promise.all([
    queryClient.invalidateQueries({
      queryKey: [...publicCatalogKeys.root, 'stats'],
      refetchType: 'none',
    }),
    queryClient.invalidateQueries({
      queryKey: [...publicCatalogKeys.root, 'list'],
      refetchType: 'none',
    }),
    queryClient.invalidateQueries({
      queryKey: [...publicCatalogKeys.root, 'popular'],
      refetchType: 'none',
    }),
    queryClient.invalidateQueries({
      queryKey: [...publicCatalogKeys.root, 'newest'],
      refetchType: 'none',
    }),
  ]);
}

export function resetPublicCatalogForSession(queryClient: QueryClient) {
  queryClient.removeQueries({
    queryKey: publicCatalogKeys.root,
    type: 'inactive',
  });
  return queryClient.resetQueries({
    queryKey: publicCatalogKeys.root,
    type: 'active',
  });
}

export const publicPluginDetailQuery = (id: string) => queryOptions({
  queryKey: publicCatalogKeys.detail(id),
  queryFn: ({ signal }) => pluginsApi.getDetailById(id, signal),
  staleTime: 60_000,
});

export const publicPluginReadmeQuery = (id: string) => queryOptions({
  queryKey: publicCatalogKeys.readme(id),
  queryFn: ({ signal }) => pluginsApi.getRepositoryReadme(id, signal),
  staleTime: 60_000,
});
