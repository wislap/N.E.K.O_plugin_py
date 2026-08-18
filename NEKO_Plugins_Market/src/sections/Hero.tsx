import { copy } from "../i18n/index.js";
import { useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Download, Users, Package, Sparkles } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { stats as fallbackStats } from '@/data';
import { formatNumber } from '@/lib/utils';
import { isDebugDataEnabled } from '@/lib/debug';
import type { MarketStats } from '@/services/types';
import { logError } from '@/lib/error-reporting';
import projectNekoEnglishLogo from '@/assets/brand/project-neko-en.png';
import { useReducedMotion } from 'framer-motion';
import { useQuery } from '@tanstack/react-query';
import { publicStatsQuery } from '@/services/public-catalog-queries';

const emptyStats: MarketStats = {
  totalPlugins: 0,
  totalDownloads: 0,
  activeDevelopers: 0,
  newPluginsThisWeek: 0,
};

export function Hero() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const shouldReduceMotion = useReducedMotion();
  const statsQuery = useQuery(publicStatsQuery());
  const stats: MarketStats = statsQuery.data
    ?? (isDebugDataEnabled ? fallbackStats : emptyStats);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const probe = document.createElement('div');
    probe.style.position = 'fixed';
    probe.style.left = '-9999px';
    probe.style.top = '-9999px';
    document.body.appendChild(probe);

    const resolvePrimaryColor = () => {
      const primaryOklch = getComputedStyle(document.documentElement)
        .getPropertyValue('--primary')
        .trim();
      probe.style.color = `oklch(${primaryOklch} / 1)`;
      return getComputedStyle(probe).color;
    };

    let primaryColor = resolvePrimaryColor();
    const themeObserver = new MutationObserver(() => {
      primaryColor = resolvePrimaryColor();
    });
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class'],
    });

    const resizeCanvas = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
    };
    resizeCanvas();
    window.addEventListener('resize', resizeCanvas);

    // Particle system
    const particles: Array<{
      x: number;
      y: number;
      vx: number;
      vy: number;
      size: number;
      opacity: number;
    }> = [];

    const drawConnections = window.innerWidth >= 768;
    const particleCount = drawConnections ? 36 : 20;
    for (let i = 0; i < particleCount; i++) {
      particles.push({
        x: Math.random() * canvas.width,
        y: Math.random() * canvas.height,
        vx: (Math.random() - 0.5) * 0.5,
        vy: (Math.random() - 0.5) * 0.5,
        size: Math.random() * 2 + 1,
        opacity: Math.random() * 0.5 + 0.2,
      });
    }

    let animationId: number | null = null;
    let previousFrame = 0;
    const minimumFrameInterval = 1000 / 30;

    const animate = (timestamp: number) => {
      if (timestamp - previousFrame < minimumFrameInterval) {
        animationId = requestAnimationFrame(animate);
        return;
      }
      previousFrame = timestamp;
      ctx.clearRect(0, 0, canvas.width, canvas.height);

      particles.forEach((particle) => {
        particle.x += particle.vx;
        particle.y += particle.vy;

        if (particle.x < 0 || particle.x > canvas.width) particle.vx *= -1;
        if (particle.y < 0 || particle.y > canvas.height) particle.vy *= -1;

        ctx.beginPath();
        ctx.arc(particle.x, particle.y, particle.size, 0, Math.PI * 2);
        ctx.globalAlpha = particle.opacity;
        ctx.fillStyle = primaryColor;
        ctx.fill();
        ctx.globalAlpha = 1;
      });

      // Draw connections
      if (drawConnections) {
        for (let i = 0; i < particles.length; i += 1) {
          const p1 = particles[i];
          for (let j = i + 1; j < particles.length; j += 1) {
            const p2 = particles[j];
          const dx = p1.x - p2.x;
          const dy = p1.y - p2.y;
          const dist = Math.sqrt(dx * dx + dy * dy);

          if (dist < 150) {
            ctx.beginPath();
            ctx.moveTo(p1.x, p1.y);
            ctx.lineTo(p2.x, p2.y);
            ctx.globalAlpha = 0.1 * (1 - dist / 150);
            ctx.strokeStyle = primaryColor;
            ctx.stroke();
            ctx.globalAlpha = 1;
          }
          }
        }
      }

      animationId = requestAnimationFrame(animate);
    };

    const updateAnimationForVisibility = () => {
      if (document.hidden) {
        if (animationId !== null) cancelAnimationFrame(animationId);
        animationId = null;
        return;
      }
      if (animationId === null) {
        previousFrame = 0;
        animationId = requestAnimationFrame(animate);
      }
    };

    document.addEventListener('visibilitychange', updateAnimationForVisibility);
    updateAnimationForVisibility();

    return () => {
      window.removeEventListener('resize', resizeCanvas);
      document.removeEventListener('visibilitychange', updateAnimationForVisibility);
      themeObserver.disconnect();
      if (animationId !== null) cancelAnimationFrame(animationId);
      probe.remove();
    };
  }, [shouldReduceMotion]);

  useEffect(() => {
    if (statsQuery.error) {
      logError(statsQuery.error, {
          title: copy("catalog:auto.hero.homePageStatisticsLoadingFailed"),
          severity: 'warn',
          context: {
            module: 'home',
            action: 'loadMarketStats',
            fallbackEnabled: isDebugDataEnabled
          }
      });
    }
  }, [statsQuery.error]);

  const statItems = [
    { icon: Package, value: stats.totalPlugins, label: copy("catalog:auto.hero.totalNumberOfPlugins") },
    { icon: Download, value: stats.totalDownloads, label: copy("catalog:auto.hero.totalDownloads") },
    { icon: Users, value: stats.activeDevelopers, label: copy("catalog:auto.hero.activeDeveloper") },
  ];

  return (
    <section className="relative min-h-screen flex items-center justify-center overflow-hidden bg-[#f8fbff] dark:bg-[#0F0F1A]">
      {/* Background gradient */}
      <div className="absolute inset-0 bg-[linear-gradient(135deg,#fbfdff_0%,#edf7ff_52%,#f7faff_100%)] dark:bg-[linear-gradient(135deg,#0F0F1A_0%,#1a0f2e_52%,#0F0F1A_100%)]" />
      <div className="absolute inset-0 bg-[radial-gradient(circle_at_50%_30%,rgba(255,255,255,0.98)_0%,rgba(255,255,255,0.56)_30%,rgba(255,255,255,0)_62%)] dark:hidden" />

      {/* Particle canvas */}
      {!shouldReduceMotion && (
        <canvas
          ref={canvasRef}
          aria-hidden="true"
          className="absolute inset-0 pointer-events-none opacity-55 dark:opacity-100"
        />
      )}

      {/* Gradient orbs */}
      <div className="absolute left-[8%] top-[16%] h-80 w-80 rounded-full bg-sky-300/15 blur-[110px] dark:left-1/4 dark:top-1/4 dark:h-96 dark:w-96 dark:bg-primary/20 dark:blur-[128px]" />
      <div className="absolute bottom-[12%] right-[8%] h-80 w-80 rounded-full bg-cyan-200/20 blur-[110px] dark:bottom-1/4 dark:right-1/4 dark:h-96 dark:w-96 dark:bg-accent/20 dark:blur-[128px]" />
      <div className="absolute inset-x-0 bottom-0 h-40 bg-gradient-to-b from-transparent to-background dark:to-[#0F0F1A]" />

      {/* Content */}
      <div className="relative z-10 max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-32 text-center">
        <div className="inline-flex items-center gap-2 px-4 py-2 bg-primary/10 border border-primary/20 rounded-full mb-8">
          <Sparkles className="w-4 h-4 text-primary" />
          <span className="text-sm text-primary/80">
            {copy("catalog:auto.hero.newThisWeek")} {stats.newPluginsThisWeek} {copy("catalog:auto.zoneCard.plugIns")}
          </span>
        </div>

        <h1 className="mb-6 flex flex-col items-center font-bold">
          <img
            src={projectNekoEnglishLogo}
            alt="Project N.E.K.O."
            className="mb-4 h-auto w-[min(76vw,20rem)] drop-shadow-[0_0_28px_rgba(64,197,241,0.2)] sm:mb-5 sm:w-[min(68vw,22rem)]"
          />
          <span className="text-5xl leading-[1.08] text-foreground drop-shadow-[0_0_30px_rgba(64,197,241,0.14)] dark:text-white sm:text-6xl md:text-7xl lg:text-8xl">
            {copy("catalog:auto.hero.plugInMarket")}
          </span>
        </h1>

        <p className="text-lg sm:text-xl text-muted-foreground max-w-2xl mx-auto mb-10">
          {copy("catalog:auto.hero.expandYourAiCompanionsToMakeNekoEven")}
          <br />
          {copy("catalog:auto.hero.discoverShareAndInstallCommunityCreatedPlugins")}
        </p>

        <div className="flex flex-col sm:flex-row items-center justify-center gap-4 mb-16">
          <Link to="/plugins">
            <Button
              size="lg"
                className="bg-gradient-to-r from-primary to-accent hover:opacity-95 text-primary-foreground px-8 py-6 text-lg rounded-xl shadow-[0_0_30px_oklch(var(--primary)/0.3)] hover:shadow-[0_0_40px_oklch(var(--primary)/0.5)] transition-all"
            >
              {copy("catalog:auto.hero.browsePlugins")}
              <ArrowRight className="w-5 h-5 ml-2" />
            </Button>
          </Link>
          <Link to="/upload">
            <Button
              size="lg"
              variant="outline"
              className="border-border bg-background/70 text-foreground hover:bg-muted hover:text-foreground px-8 py-6 text-lg rounded-xl"
            >
              {copy("catalog:auto.hero.uploadPlugin")}
            </Button>
          </Link>
        </div>

        {/* Stats */}
        <div className="grid grid-cols-3 gap-8 max-w-2xl mx-auto">
          {statItems.map((item) => (
            <div key={item.label} className="text-center">
              <div className="flex items-center justify-center gap-2 mb-2">
                <item.icon className="w-5 h-5 text-primary" />
                <span className="text-2xl sm:text-3xl font-bold text-foreground dark:text-white">
                  {formatNumber(item.value)}
                </span>
              </div>
              <span className="text-sm text-muted-foreground">{item.label}</span>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
