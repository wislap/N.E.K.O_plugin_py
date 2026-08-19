import { copy } from "../i18n/index.js";
import { useState, useEffect, useMemo } from 'react';
import { Navigate, useSearchParams } from 'react-router-dom';
import { AnimatePresence, LayoutGroup, motion, useReducedMotion } from 'framer-motion';
import { Search, Grid3X3, List, SlidersHorizontal } from 'lucide-react';
import { PluginCard } from '@/components/PluginCard';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { zones } from '@/data';
import type { PluginQuery } from '@/services/types';
import { softReveal } from '@/lib/animations';
import { getErrorMessage, reportError } from '@/lib/error-reporting';
import { localizedZone } from '@/i18n/taxonomy';
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { publicPluginListQuery } from '@/services/public-catalog-queries';
import {
  clampPluginListPage,
  getPluginPaginationItems,
  parsePluginListQuery,
  pluginListPageNeedsCanonicalization,
  type PluginSortOption,
  updatePluginListSearchParams,
} from '@/lib/plugin-list-state';

type ViewMode = 'grid' | 'list';

const serviceSortFields: Record<PluginSortOption, NonNullable<PluginQuery['sort_by']>> = {
  default: 'catalog',
  downloads: 'download_count',
  likes: 'likes',
  latest: 'updated_at',
};

function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debouncedValue, setDebouncedValue] = useState(value);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedValue(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [delayMs, value]);

  return debouncedValue;
}

export function Plugins() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [viewMode, setViewMode] = useState<ViewMode>('grid');
  const queryClient = useQueryClient();
  const prefersReducedMotion = useReducedMotion();
  const itemsPerPage = 9;
  const query = parsePluginListQuery(searchParams);
  const searchQuery = query.search;
  const debouncedSearchQuery = useDebouncedValue(searchQuery, 250);
  const selectedZone = query.zone;
  const sortBy = query.sort;
  const sortField = serviceSortFields[sortBy];
  const serviceQuery = useMemo<PluginQuery>(() => ({
    q: debouncedSearchQuery || undefined,
    zone: selectedZone === 'all' ? undefined : selectedZone,
    sort_by: sortField,
    sort_order: 'desc',
    page: query.page,
    page_size: itemsPerPage,
  }), [debouncedSearchQuery, query.page, selectedZone, sortField]);
  const listQuery = useQuery({
    ...publicPluginListQuery(serviceQuery),
    placeholderData: keepPreviousData,
  });
  const plugins = listQuery.data?.items ?? [];
  const totalPlugins = listQuery.data?.total ?? 0;
  const totalPages = listQuery.data?.total_pages ?? 0;
  const currentPage = clampPluginListPage(query.page, totalPages);
  const errorMessage = listQuery.error
    ? getErrorMessage(listQuery.error, copy("catalog:auto.plugins.pluginListLoadingFailed"))
    : '';

  useEffect(() => {
    if (!listQuery.error) return;
    reportError(listQuery.error, {
      title: copy("catalog:auto.plugins.pluginListLoadingFailed"),
      context: {
        module: 'plugins',
        action: 'list',
        pageSize: itemsPerPage,
      },
    });
  }, [listQuery.error]);

  useEffect(() => {
    if (!listQuery.data || listQuery.isPlaceholderData) return;

    for (const page of [currentPage - 1, currentPage + 1]) {
      if (page < 1 || page > totalPages) continue;
      void queryClient.prefetchQuery(publicPluginListQuery({
        ...serviceQuery,
        page,
      }));
    }
  }, [
    currentPage,
    listQuery.data,
    listQuery.isPlaceholderData,
    queryClient,
    serviceQuery,
    totalPages,
  ]);

  if (
    !listQuery.isPending
    && !listQuery.isPlaceholderData
    && pluginListPageNeedsCanonicalization(searchParams, currentPage)
  ) {
    const canonicalParams = updatePluginListSearchParams(
      searchParams,
      { page: currentPage },
    );
    return (
      <Navigate
        replace
        to={{ pathname: '/plugins', search: canonicalParams.toString() }}
      />
    );
  }

  const handleSearch = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const query = String(new FormData(e.currentTarget).get('search') ?? '').trim();
    setSearchParams(updatePluginListSearchParams(searchParams, { search: query }));
  };

  const handleZoneChange = (zone: string) => {
    setSearchParams(updatePluginListSearchParams(searchParams, { zone }));
  };

  const handleSortChange = (sort: PluginSortOption) => {
    setSearchParams(updatePluginListSearchParams(searchParams, { sort }));
  };

  const handlePageChange = (page: number) => {
    setSearchParams(updatePluginListSearchParams(searchParams, { page }));
  };

  return (
    <main className="min-h-screen bg-[#0F0F1A] pt-24 pb-20">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        {/* Header */}
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-white mb-2">{copy("catalog:auto.plugins.allPlugins")}</h1>
          <p className="text-slate-400">
            {copy("catalog:auto.plugins.common")} {totalPlugins} {copy("catalog:auto.zoneCard.plugIns")}
          </p>
        </div>

        {/* Filters */}
        <div className="flex flex-col lg:flex-row gap-4 mb-8">
          {/* Search */}
          <form key={searchQuery} onSubmit={handleSearch} className="flex-1">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
              <Input
                type="text"
                name="search"
                placeholder={copy("catalog:auto.plugins.searchPlugins")}
                defaultValue={searchQuery}
                className="w-full pl-10 pr-4 py-2 bg-[#1A1A2E] border-slate-700 text-slate-200 placeholder:text-slate-500 focus:border-ring focus:ring-ring/20"
              />
            </div>
          </form>

          {/* Zone Filter */}
          <div className="flex items-center gap-2 overflow-x-auto pb-2 lg:pb-0">
            <Button
              variant={selectedZone === 'all' ? 'default' : 'outline'}
              size="sm"
              onClick={() => handleZoneChange('all')}
              className={
                selectedZone === 'all'
                  ? 'bg-primary text-primary-foreground hover:bg-primary/90'
                  : 'border-slate-700 text-slate-400 hover:text-white hover:bg-slate-800'
              }
            >
              {copy("catalog:auto.plugins.all")}
            </Button>
            {zones.map((zone) => (
              <Button
                key={zone.id}
                variant={selectedZone === zone.id ? 'default' : 'outline'}
                size="sm"
                onClick={() => handleZoneChange(zone.id)}
                className={
                  selectedZone === zone.id
                    ? 'bg-primary text-primary-foreground hover:bg-primary/90'
                    : 'border-slate-700 text-slate-400 hover:text-white hover:bg-slate-800'
                }
              >
                {localizedZone(zone).name}
              </Button>
            ))}
          </div>
        </div>

        {/* Toolbar */}
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="w-4 h-4 text-slate-400" />
            <Select value={sortBy} onValueChange={handleSortChange}>
              <SelectTrigger className="w-40 bg-[#1A1A2E] border-slate-700 text-slate-200">
                <SelectValue placeholder={copy("catalog:auto.plugins.sortBy")} />
              </SelectTrigger>
              <SelectContent className="bg-[#1A1A2E] border-slate-700">
                <SelectItem value="default">{copy("catalog:auto.plugins.defaultSort")}</SelectItem>
                <SelectItem value="downloads">{copy("catalog:auto.plugins.downloads")}</SelectItem>
                <SelectItem value="likes">{copy("catalog:auto.plugins.numberOfLikes")}</SelectItem>
                <SelectItem value="latest">{copy("catalog:auto.plugins.latestReleases")}</SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div className="flex items-center gap-1 bg-[#1A1A2E] rounded-lg p-1">
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setViewMode('grid')}
              aria-label={copy("catalog:auto.plugins.gridView")}
              aria-pressed={viewMode === 'grid'}
              className={
                viewMode === 'grid'
                  ? 'bg-primary text-primary-foreground hover:bg-primary/90'
                  : 'text-slate-400 hover:text-white hover:bg-slate-800'
              }
            >
              <Grid3X3 className="w-4 h-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setViewMode('list')}
              aria-label={copy("catalog:auto.plugins.listView")}
              aria-pressed={viewMode === 'list'}
              className={
                viewMode === 'list'
                  ? 'bg-primary text-primary-foreground hover:bg-primary/90'
                  : 'text-slate-400 hover:text-white hover:bg-slate-800'
              }
            >
              <List className="w-4 h-4" />
            </Button>
          </div>
        </div>

        {/* Plugin Grid/List */}
        {listQuery.isPending ? (
          <div className="py-20 text-center">
            <p className="text-lg text-slate-400">{copy("catalog:auto.plugins.loadingPlugin")}</p>
          </div>
        ) : errorMessage ? (
          <div className="py-20 text-center">
            <p className="text-lg text-red-400">{errorMessage}</p>
          </div>
        ) : (
          <LayoutGroup id="plugin-catalog">
            <motion.section layout className="min-h-[24rem]">
              <motion.div
                layout
                aria-busy={listQuery.isFetching}
                className={`${viewMode === 'grid'
                  ? 'grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-3'
                  : 'flex flex-col gap-4'} transition-opacity duration-150 ${
                  listQuery.isFetching ? 'opacity-65' : 'opacity-100'
                }`}
              >
                <AnimatePresence initial={false} mode="popLayout">
                  {plugins.map((plugin) => (
                    <motion.div
                      key={plugin.id}
                      layout
                      initial={prefersReducedMotion ? false : { opacity: 0, y: 12, scale: 0.985 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, y: -8, scale: 0.985 }}
                      transition={prefersReducedMotion
                        ? { duration: 0.01 }
                        : {
                            layout: { duration: 0.34, ease: [0.22, 1, 0.36, 1] },
                            opacity: { duration: 0.2 },
                            y: { duration: 0.24, ease: [0.22, 1, 0.36, 1] },
                            scale: { duration: 0.24, ease: [0.22, 1, 0.36, 1] },
                          }}
                      className="h-full"
                    >
                      <PluginCard plugin={plugin} variant={viewMode} animateEntrance={false} />
                    </motion.div>
                  ))}
                </AnimatePresence>
              </motion.div>

              <AnimatePresence initial={false}>
                {plugins.length === 0 && (
                  <motion.div
                    key="empty-catalog"
                    variants={softReveal}
                    initial="initial"
                    animate="animate"
                    exit="exit"
                    className="flex min-h-[24rem] items-center justify-center text-center"
                  >
                    <p className="text-lg text-slate-400">{copy("catalog:auto.plugins.noMatchingPluginFound")}</p>
                  </motion.div>
                )}
              </AnimatePresence>
            </motion.section>
          </LayoutGroup>
        )}

        {/* Pagination */}
        {totalPages > 1 && (
          <nav
            aria-label={copy("catalog:auto.plugins.pagination")}
            className="flex items-center justify-center gap-2 mt-12"
          >
            <Button
              variant="outline"
              size="sm"
              onClick={() => handlePageChange(Math.max(1, currentPage - 1))}
              disabled={currentPage === 1}
              className="border-slate-700 text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {copy("catalog:auto.plugins.previousPage")}
            </Button>
            {getPluginPaginationItems(currentPage, totalPages).map((item, index) => item === 'ellipsis' ? (
              <span
                key={`ellipsis-${index}`}
                aria-hidden="true"
                className="px-1 text-slate-500"
              >
                …
              </span>
            ) : (
              <Button
                key={item}
                variant={currentPage === item ? 'default' : 'outline'}
                size="sm"
                onClick={() => handlePageChange(item)}
                className={
                  currentPage === item
                    ? 'bg-primary text-primary-foreground hover:bg-primary/90'
                    : 'border-slate-700 text-slate-400 hover:text-white hover:bg-slate-800'
                }
              >
                {item}
              </Button>
            ))}
            <Button
              variant="outline"
              size="sm"
              onClick={() => handlePageChange(Math.min(totalPages, currentPage + 1))}
              disabled={currentPage === totalPages}
              className="border-slate-700 text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {copy("catalog:auto.plugins.nextPage")}
            </Button>
          </nav>
        )}
      </div>
    </main>
  );
}
