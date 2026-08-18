import { DeferredSection } from '@/components/DeferredSection';
import { Hero } from '@/sections/Hero';
import { ZonesSection } from '@/sections/ZonesSection';
import { PopularPlugins } from '@/sections/PopularPlugins';
import { LatestPlugins } from '@/sections/LatestPlugins';

export function Home() {
  return (
    <main className="min-h-screen bg-[#0F0F1A]">
      <Hero />
      <DeferredSection placeholder={<div aria-hidden="true" className="min-h-[32rem]" />}><ZonesSection /></DeferredSection>
      <DeferredSection placeholder={<div aria-hidden="true" className="min-h-[34rem]" />}><PopularPlugins /></DeferredSection>
      <DeferredSection placeholder={<div aria-hidden="true" className="min-h-[34rem]" />}><LatestPlugins /></DeferredSection>
    </main>
  );
}