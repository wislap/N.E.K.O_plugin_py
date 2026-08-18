import { lazy, Suspense } from 'react';
import { Bot, Shield } from 'lucide-react';
import { copy } from '@/i18n';
import { formatDate } from '@/lib/utils';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import type { RepositoryReadmeResponse } from '@/services/plugins';
import type { Plugin } from '@/types';
import type { SetURLSearchParams } from 'react-router-dom';

const RepositoryReadme = lazy(() => import('@/components/RepositoryReadme'));
const VersionList = lazy(() => import('@/components/versions/VersionList').then(({ VersionList: Component }) => ({ default: Component })));
const PluginIssuesPanel = lazy(() => import('@/components/issues/PluginIssuesPanel').then(({ PluginIssuesPanel: Component }) => ({ default: Component })));
const PluginCommentsPanel = lazy(() => import('@/components/conversations/PluginCommentsPanel').then(({ PluginCommentsPanel: Component }) => ({ default: Component })));

const ratingColors: Record<string, string> = {
  S: '#FFD700',
  A: '#C084FC',
  B: '#60A5FA',
  C: '#4ADE80',
  D: '#9CA3AF',
};

function TabFallback() {
  return <p className="text-slate-400">{copy("catalog:auto.pluginDetail.loadingPluginDetails")}</p>;
}

type PluginDetailTabsProps = {
  activeTab: string;
  autoOpenPublish: boolean;
  canAuthorManage: boolean;
  isAdmin: boolean;
  isReadmeLoading: boolean;
  plugin: Plugin;
  pluginId: number;
  readme: RepositoryReadmeResponse | null;
  searchParams: URLSearchParams;
  setSearchParams: SetURLSearchParams;
};

export function PluginDetailTabs({
  activeTab,
  autoOpenPublish,
  canAuthorManage,
  isAdmin,
  isReadmeLoading,
  plugin,
  pluginId,
  readme,
  searchParams,
  setSearchParams,
}: PluginDetailTabsProps) {
  const updateTab = (value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value === 'readme') {
      next.delete('tab');
      next.delete('issue');
    } else {
      next.set('tab', value);
      if (value !== 'issues') next.delete('issue');
    }
    setSearchParams(next, { replace: true });
  };

  return (
    <Tabs value={activeTab} onValueChange={updateTab}>
      <TabsList className="bg-[#1A1A2E] border border-slate-800/50 p-1 mb-6">
        <TabsTrigger value="readme" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground text-slate-400">README</TabsTrigger>
        <TabsTrigger value="versions" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground text-slate-400">{copy("catalog:auto.pluginDetail.version")}</TabsTrigger>
        <TabsTrigger value="ratings" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground text-slate-400">{copy("catalog:auto.pluginDetail.rating")}</TabsTrigger>
        <TabsTrigger value="issues" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground text-slate-400">Issue</TabsTrigger>
        <TabsTrigger value="reviews" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground text-slate-400">{copy("catalog:auto.pluginDetail.comment")}</TabsTrigger>
      </TabsList>

      <TabsContent value="readme" className="mt-0">
        <div className="bg-[#1A1A2E] border border-slate-800/50 rounded-2xl p-6 md:p-8">
          {isReadmeLoading ? (
            <p className="text-slate-400">{copy("catalog:auto.pluginDetail.repositoryReadmeLoading")}</p>
          ) : readme?.availability === 'available' && readme.content ? (
            <Suspense fallback={<p className="text-slate-400">{copy("catalog:auto.pluginDetail.repositoryReadmeRendering")}</p>}>
              <RepositoryReadme content={readme.content} repositoryUrl={readme.repository_url} sourceRef={readme.source_ref} />
            </Suspense>
          ) : readme?.availability === 'temporarily_unavailable' ? (
            <p className="text-slate-400">{copy("catalog:auto.pluginDetail.repositoryReadmeTemporarilyUnavailable")}</p>
          ) : (
            <p className="text-slate-400">{copy("catalog:auto.pluginDetail.repositoryReadmeUnavailable")}</p>
          )}
        </div>
      </TabsContent>

      <TabsContent value="versions" className="mt-0">
        <Suspense fallback={<TabFallback />}>
          <div className="bg-[#1A1A2E] border border-slate-800/50 rounded-2xl p-6 md:p-8">
            <VersionList
              pluginId={pluginId}
              canAuthorManage={canAuthorManage}
              isAdmin={isAdmin}
              autoOpenPublish={autoOpenPublish}
              onAutoOpenConsumed={() => {
                const next = new URLSearchParams(searchParams);
                next.delete('action');
                setSearchParams(next, { replace: true });
              }}
            />
          </div>
        </Suspense>
      </TabsContent>

      <TabsContent value="ratings" className="mt-0">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <RatingCard title={copy("catalog:auto.pluginDetail.aiIntelligentRating")} description={copy("catalog:auto.pluginDetail.basedOnCodeAnalysisAndFunctionalEvaluation")} icon={<Bot className="w-5 h-5 text-primary" />} rating={plugin.aiRating} empty={copy("catalog:auto.pluginDetail.noAiRatingYet")} />
          <RatingCard title={copy("catalog:auto.pluginDetail.officialRating")} description={copy("catalog:auto.pluginDetail.administratorManualReviewAndRating")} icon={<Shield className="w-5 h-5 text-primary" />} rating={plugin.adminRating} empty={copy("catalog:auto.pluginDetail.noOfficialRatingYet")} />
        </div>
      </TabsContent>

      <TabsContent value="issues" className="mt-0">
        <Suspense fallback={<TabFallback />}><PluginIssuesPanel key={plugin.id} pluginId={pluginId} /></Suspense>
      </TabsContent>

      <TabsContent value="reviews" className="mt-0">
        <Suspense fallback={<TabFallback />}><PluginCommentsPanel key={plugin.id} pluginId={pluginId} /></Suspense>
      </TabsContent>
    </Tabs>
  );
}

function RatingCard({ title, description, icon, rating, empty }: {
  title: string;
  description: string;
  icon: React.ReactNode;
  rating: Plugin['aiRating'];
  empty: string;
}) {
  return (
    <div className="bg-[#1A1A2E] border border-slate-800/50 rounded-2xl p-6">
      <div className="flex items-center gap-3 mb-6">
        <div className="w-10 h-10 rounded-xl bg-primary/20 flex items-center justify-center">{icon}</div>
        <div><h3 className="text-lg font-semibold text-white">{title}</h3><p className="text-sm text-slate-500">{description}</p></div>
      </div>
      {rating ? (
        <>
          <div className="space-y-3">
            {[
              [copy("catalog:auto.ratingBadge.functional"), rating.functionality],
              [copy("catalog:auto.ratingBadge.security"), rating.security],
              [copy("catalog:auto.ratingBadge.documentationCompleteness"), rating.documentation],
            ].map(([label, grade]) => (
              <div key={label} className="flex items-center justify-between p-3 bg-[#0F0F1A] rounded-lg">
                <span className="text-slate-400">{label}</span>
                <span className="w-8 h-8 rounded-lg flex items-center justify-center text-lg font-bold" style={{ backgroundColor: `${ratingColors[grade]}20`, color: ratingColors[grade] }}>{grade}</span>
              </div>
            ))}
          </div>
          <p className="text-sm text-slate-500 mt-4">{copy("catalog:auto.pluginDetail.ratingTime")} {rating.ratedAt ? formatDate(rating.ratedAt) : copy("catalog:auto.pluginDetail.unknown")}</p>
        </>
      ) : <div className="rounded-lg bg-[#0F0F1A] p-4 text-sm text-slate-500">{empty}</div>}
    </div>
  );
}
