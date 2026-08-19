import { copy } from "../i18n/index.js";
import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { Download, ExternalLink, Package, ThumbsUp } from 'lucide-react';

import { PluginCard } from '@/components/PluginCard';
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar';
import { authorsApi } from '@/services/authors';
import type { Plugin } from '@/types';
import type { PublicAuthor } from '@/services/types';
import { formatNumber } from '@/lib/utils';
import { getErrorMessage, reportError } from '@/lib/error-reporting';

function safeWebsite(value?: string | null) {
  return value && /^https?:\/\//i.test(value) ? value : null;
}

export function AuthorProfile() {
  const { id } = useParams<{ id: string }>();
  const authorId = Number(id);
  const [author, setAuthor] = useState<PublicAuthor | null>(null);
  const [plugins, setPlugins] = useState<Plugin[]>([]);
  const [pluginPage, setPluginPage] = useState(1);
  const [hasMorePlugins, setHasMorePlugins] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [loadingMoreAuthorId, setLoadingMoreAuthorId] = useState<number | null>(null);
  const [errorMessage, setErrorMessage] = useState('');
  const authorGeneration = useRef(0);

  useEffect(() => {
    ++authorGeneration.current;
    let isMounted = true;

    async function loadAuthor() {
      if (!Number.isInteger(authorId) || authorId < 1) {
        setErrorMessage(copy("catalog:auto.authorProfile.theAuthorDoesNotExist"));
        setIsLoading(false);
        return;
      }
      try {
        setIsLoading(true);
        setErrorMessage('');
        const [profile, publishedPlugins] = await Promise.all([
          authorsApi.get(authorId),
          authorsApi.plugins(authorId),
        ]);
        if (isMounted) {
          setAuthor(profile);
          setPlugins(publishedPlugins.items);
          setPluginPage(publishedPlugins.page ?? 1);
          setHasMorePlugins(Boolean(publishedPlugins.has_next));
        }
      } catch (error) {
        if (isMounted) {
          setErrorMessage(getErrorMessage(error, copy("catalog:auto.authorProfile.authorProfileFailedToLoad")));
        }
        reportError(error, {
          title: copy("catalog:auto.authorProfile.authorProfileFailedToLoad"),
          context: { module: 'authorProfile', action: 'load', authorId },
        });
      } finally {
        if (isMounted) setIsLoading(false);
      }
    }

    void loadAuthor();
    return () => {
      isMounted = false;
      authorGeneration.current += 1;
    };
  }, [authorId]);

  async function loadMorePlugins() {
    if (loadingMoreAuthorId === authorId || !hasMorePlugins) return;
    const generation = authorGeneration.current;
    setLoadingMoreAuthorId(authorId);
    try {
      const nextPage = await authorsApi.plugins(authorId, pluginPage + 1);
      if (generation !== authorGeneration.current) return;
      setPlugins((current) => [...current, ...nextPage.items]);
      setPluginPage(nextPage.page ?? pluginPage + 1);
      setHasMorePlugins(Boolean(nextPage.has_next));
    } catch (error) {
      if (generation !== authorGeneration.current) return;
      reportError(error, {
        title: copy("catalog:auto.authorProfile.morePluginsFailedToLoad"),
        context: { module: 'authorProfile', action: 'loadMore', authorId },
      });
    } finally {
      if (generation === authorGeneration.current) {
        setLoadingMoreAuthorId(null);
      }
    }
  }

  if (isLoading) {
    return (
      <main className="min-h-screen bg-[#0F0F1A] px-4 pb-20 pt-28">
        <div className="mx-auto h-48 max-w-5xl animate-pulse rounded-2xl bg-[#1A1A2E]" />
      </main>
    );
  }

  if (!author || errorMessage) {
    return (
      <main className="min-h-screen bg-[#0F0F1A] px-4 pb-20 pt-28 text-center">
        <h1 className="text-2xl font-semibold text-white">{copy("catalog:auto.authorProfile.authorProfileNotAvailable")}</h1>
        <p className="mt-3 text-slate-400">{errorMessage || copy("catalog:auto.authorProfile.theAuthorDoesNotExist")}</p>
        <Link className="mt-6 inline-block text-primary hover:underline" to="/plugins">
          {copy("catalog:auto.authorProfile.returnToPluginList")}
        </Link>
      </main>
    );
  }

  const label = author.display_name || author.username;
  const website = safeWebsite(author.website);
  const stats = [
    { label: copy("catalog:auto.authorProfile.publicPlugin"), value: author.stats.published_plugins, icon: Package },
    { label: copy("catalog:auto.authorProfile.totalDownloads"), value: author.stats.total_downloads, icon: Download },
    { label: copy("catalog:auto.authorProfile.totalLikes"), value: author.stats.total_likes, icon: ThumbsUp },
  ];

  return (
    <main className="min-h-screen bg-[#0F0F1A] px-4 pb-20 pt-28 sm:px-6">
      <div className="mx-auto max-w-6xl">
        <section className="rounded-2xl border border-slate-800/70 bg-[#1A1A2E] p-6 sm:p-8">
          <div className="flex flex-col gap-6 sm:flex-row sm:items-start">
            <Avatar className="h-20 w-20">
              <AvatarImage src={author.avatar_url ?? undefined} alt={label} />
              <AvatarFallback className="bg-primary text-2xl text-primary-foreground">
                {label[0]}
              </AvatarFallback>
            </Avatar>
            <div className="min-w-0 flex-1">
              <h1 className="break-words text-3xl font-bold text-white">{label}</h1>
              <p className="mt-1 text-sm text-slate-500">@{author.username}</p>
              {author.bio && <p className="mt-4 max-w-3xl text-slate-300">{author.bio}</p>}
              {website && (
                <a
                  href={website}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-4 inline-flex items-center gap-1 text-sm text-primary hover:underline"
                >
                  {copy("catalog:auto.authorProfile.personalWebsite")} <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
            </div>
          </div>
          <div className="mt-8 grid gap-3 sm:grid-cols-3">
            {stats.map(({ label: statLabel, value, icon: Icon }) => (
              <div key={statLabel} className="rounded-xl bg-slate-950/40 p-4">
                <Icon className="h-4 w-4 text-primary" />
                <div className="mt-2 text-2xl font-semibold text-white">{formatNumber(value)}</div>
                <div className="text-sm text-slate-500">{statLabel}</div>
              </div>
            ))}
          </div>
        </section>

        <section className="mt-10">
          <h2 className="mb-5 text-2xl font-semibold text-white">{copy("catalog:auto.authorProfile.publicPlugin")}</h2>
          <div className="grid gap-5 md:grid-cols-2 lg:grid-cols-3">
            {plugins.map((plugin) => <PluginCard key={plugin.id} plugin={plugin} />)}
          </div>
          {hasMorePlugins && (
            <div className="mt-8 text-center">
              <button
                type="button"
                onClick={() => void loadMorePlugins()}
                disabled={loadingMoreAuthorId === authorId}
                className="rounded-lg border border-slate-700 px-5 py-2 text-sm text-slate-200 hover:border-primary hover:text-primary disabled:cursor-wait disabled:opacity-60"
              >
                {loadingMoreAuthorId === authorId ? copy("catalog:auto.authorProfile.loading") : copy("catalog:auto.authorProfile.loadMore")}
              </button>
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
