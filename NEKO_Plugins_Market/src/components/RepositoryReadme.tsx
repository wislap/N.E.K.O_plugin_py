import type { ComponentPropsWithoutRef } from 'react';
import ReactMarkdown from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import remarkGfm from 'remark-gfm';


type RepositoryReadmeProps = {
  content: string;
  repositoryUrl: string | null;
  sourceRef: string | null;
};


function externalUrl(value: string) {
  return /^(?:https?:|mailto:)/i.test(value) || value.startsWith('//');
}


function resolveRepositoryUrl(
  value: string | undefined,
  repositoryUrl: string | null,
  sourceRef: string | null,
  kind: 'link' | 'image',
) {
  if (
    !value
    || value.startsWith('#')
    || externalUrl(value)
    || !repositoryUrl
    || !sourceRef
  ) return value;
  if (value.startsWith('/')) {
    return new URL(value, 'https://github.com').toString();
  }

  const canonicalRepository = repositoryUrl.replace(/\/+$/, '');
  const base = kind === 'image'
    ? canonicalRepository.replace('https://github.com/', 'https://raw.githubusercontent.com/')
    : `${canonicalRepository}/blob`;
  const repositoryBase = `${base}/${encodeURIComponent(sourceRef)}/`;
  const resolved = new URL(value, repositoryBase).toString();
  return resolved.startsWith(repositoryBase) ? resolved : canonicalRepository;
}


function RepositoryLink({
  href,
  repositoryUrl,
  sourceRef,
  ...props
}: ComponentPropsWithoutRef<'a'> & Omit<RepositoryReadmeProps, 'content'>) {
  return (
    <a
      {...props}
      href={resolveRepositoryUrl(href, repositoryUrl, sourceRef, 'link')}
    />
  );
}


function RepositoryImage({
  src,
  repositoryUrl,
  sourceRef,
  ...props
}: ComponentPropsWithoutRef<'img'> & Omit<RepositoryReadmeProps, 'content'>) {
  return (
    <img
      {...props}
      src={resolveRepositoryUrl(src, repositoryUrl, sourceRef, 'image')}
    />
  );
}


export default function RepositoryReadme({
  content,
  repositoryUrl,
  sourceRef,
}: RepositoryReadmeProps) {
  return (
    <div className="plugin-readme prose max-w-none dark:prose-invert">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeHighlight]}
        components={{
          a: (props) => (
            <RepositoryLink
              {...props}
              repositoryUrl={repositoryUrl}
              sourceRef={sourceRef}
            />
          ),
          img: (props) => (
            <RepositoryImage
              {...props}
              repositoryUrl={repositoryUrl}
              sourceRef={sourceRef}
            />
          ),
          table: ({ children }) => (
            <div className="readme-table-shell not-prose my-6 overflow-x-auto rounded-lg border">
              <table className="min-w-full text-sm">{children}</table>
            </div>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
