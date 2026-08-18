import { useEffect, useRef, useState, type ReactNode } from 'react';

type DeferredSectionProps = {
  children: ReactNode;
  placeholder?: ReactNode;
  rootMargin?: string;
};

export function DeferredSection({
  children,
  placeholder = null,
  rootMargin = '0px',
}: DeferredSectionProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [shouldRender, setShouldRender] = useState(
    () => typeof window === 'undefined' || !('IntersectionObserver' in window),
  );

  useEffect(() => {
    const container = containerRef.current;
    if (!container || shouldRender) return;

    if (!('IntersectionObserver' in window)) {
      return;
    }

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setShouldRender(true);
          observer.disconnect();
        }
      },
      { rootMargin },
    );
    observer.observe(container);
    return () => observer.disconnect();
  }, [rootMargin, shouldRender]);

  return <div ref={containerRef}>{shouldRender ? children : placeholder}</div>;
}
