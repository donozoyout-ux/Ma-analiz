"use client";

import { useState } from "react";

export function StatisticsAnalysis() {
  const [period, setPeriod] = useState("son-30-gun");

  return (
    <section className="bg-background text-on-background font-body antialiased">
      <div className="min-h-[1024px] flex flex-col lg:flex-row">
        {/* Persistent Left Sidebar */}
        <aside className="w-full lg:w-60 shrink-0 bg-surface border-b lg:border-b-0 lg:border-r border-outline-variant flex flex-col justify-between p-4 lg:min-h-[1024px]">
          <div className="flex flex-col gap-6">
            {/* Brand Mark */}
            <div className="flex items-center justify-between lg:justify-start gap-2 px-2 py-1">
              <div className="flex items-center gap-2">
                <div className="w-8 h-8 rounded bg-primary-container text-on-primary-container flex items-center justify-center">
                  <span className="material-symbols-outlined text-title-md" aria-hidden="true">query_stats</span>
                </div>
                <div className="flex flex-col">
                  <h3 className="font-headline text-title-md text-on-surface tracking-tight">MA-ANALİZ</h3>
                  <p className="font-label text-label-sm text-outline">Futbol Veri Platformu</p>
                </div>
              </div>
            </div>

            {/* Primary Navigation */}
            <nav aria-label="Ana menü" className="flex flex-row lg:flex-col gap-2 overflow-x-auto lg:overflow-visible">
              <a href="#genel-bakis" className="flex items-center justify-between gap-2 px-3 py-2 rounded text-on-surface-variant hover:bg-surface-container hover:text-on-surface font-label text-label-lg transition-colors duration-state-change shrink-0">
                <span className="flex items-center gap-2">
                  <span className="material-symbols-outlined text-title-md" aria-hidden="true">dashboard</span>
                  <span className="text-label-lg">Genel Bakış</span>
                </span>
              </a>

              <a href="#mac-merkezi" className="flex items-center justify-between gap-2 px-3 py-2 rounded text-on-surface-variant hover:bg-surface-container hover:text-on-surface font-label text-label-lg transition-colors duration-state-change shrink-0">
                <span className="flex items-center gap-2">
                  <span className="material-symbols-outlined text-title-md" aria-hidden="true">sports_soccer</span>
                  <span className="text-label-lg">Maç Merkezi</span>
                  <span className="inline-flex items-center justify-center px-2 py-0.5 rounded-full bg-surface-container-high text-on-surface border border-outline-variant font-mono tabular-nums">
                    <span className="text-mono-sm">5</span>
                  </span>
                </span>
              </a>

              <a href="#ai-tahminleri" className="flex items-center justify-between gap-2 px-3 py-2 rounded text-on-surface-variant hover:bg-surface-container hover:text-on-surface font-label text-label-lg transition-colors duration-state-change shrink-0">
                <span className="flex items-center gap-2">
                  <span className="material-symbols-outlined text-title-md" aria-hidden="true">auto_awesome</span>
                  <span className="text-label-lg">AI Tahminleri</span>
                  <span className="inline-flex items-center justify-center px-2 py-0.5 rounded-full bg-surface-container-high text-on-surface border border-outline-variant font-mono tabular-nums">
                    <span className="text-mono-sm">4</span>
                  </span>
                </span>
              </a>

              <a href="#istatistik-analiz" aria-current="page" className="flex items-center justify-between gap-2 px-3 py-2 rounded bg-surface-container-high text-primary border border-outline-variant font-label text-label-lg shrink-0">
                <span className="flex items-center gap-2">
                  <span className="material-symbols-outlined text-title-md" style={{ fontVariationSettings: '"FILL" 1' }} aria-hidden="true">bar_chart</span>
                  <span className="text-label-lg">İstatistik & Analiz</span>
                </span>
              </a>

              <a href="#veri-arsivi" className="flex items-center justify-between gap-2 px-3 py-2 rounded text-on-surface-variant hover:bg-surface-container hover:text-on-surface font-label text-label-lg transition-colors duration-state-change shrink-0">
                <span className="flex items-center gap-2">
                  <span className="material-symbols-outlined text-title-md" aria-hidden="true">inventory_2</span>
                  <span className="text-label-lg">Veri Arşivi</span>
                </span>
              </a>
            </nav>
          </div>

          {/* Bottom Settings Link */}
          <div className="hidden lg:flex flex-col gap-2 pt-4 border-t border-outline-variant">
            <a href="#ayarlar" className="flex items-center gap-2 px-3 py-2 rounded text-outline hover:bg-surface-container hover:text-on-surface font-label text-label-lg transition-colors duration-state-change">
              <span className="material-symbols-outlined text-title-md" aria-hidden="true">settings</span>
              <span className="text-label-lg">Yönetim & Ayarlar</span>
            </a>
          </div>
        </aside>

        {/* Main Workspace */}
        <main className="flex-1 min-w-0 p-6 flex flex-col gap-section max-w-7xl">

          {/* Header */}
          <header className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-outline-variant">
            <div className="flex flex-col sm:flex-row gap-2">
              <h1 className="font-headline text-headline-lg text-on-surface text-balance">İstatistik & Analiz</h1>
              <p className="font-body text-body-md text-outline text-pretty">Takım form istatistikleri, gol dengesi ve doğrulanmış tahmin performansı.</p>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <select aria-label="Dönem seçimi" className="rounded bg-surface-container-low border border-outline-variant text-on-surface font-label text-label-lg px-3 py-2 focus:border-primary focus:ring-0">
                <option>Son 30 Gün</option>
                <option>Son 7 Gün</option>
                <option>2026-27 Sezonu</option>
              </select>
            </div>
          </header>

          {/* Team Selector Bar */}
          <section aria-label="Takım seçimi" className="bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col sm:flex-row sm:items-end justify-between gap-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 flex-1">
              <div className="flex flex-col gap-1">
                <label className="font-label text-label-sm text-outline uppercase">Lig</label>
                <select className="w-full rounded bg-surface-container border border-outline-variant text-on-surface font-body text-body-md px-3 py-2 focus:border-primary focus:ring-0">
                  <option>Bundesliga (2026-27)</option>
                  <option>2. Bundesliga (2026-27)</option>
                </select>
              </div>
              <div className="flex flex-col gap-1">
                <label className="font-label text-label-sm text-outline uppercase">Takım Adı</label>
                <input id="team-name" type="text" value="FC Bayern München" className="w-full rounded bg-surface-container border border-outline-variant text-on-surface font-body text-body-md px-3 py-2 focus:border-primary focus:ring-0" />
              </div>
            </div>
            <button className="inline-flex items-center justify-center gap-2 px-5 py-2 rounded bg-primary text-on-primary font-label text-label-lg transition-colors duration-state-change hover:bg-primary-container shrink-0">
              <span className="text-label-lg">Analiz Et</span>
            </button>
          </section>

          {/* 4-Column Primary Stats */}
          <section aria-label="Takım temel istatistikleri" className="grid grid-cols-2 lg:grid-cols-4 gap-4 items-stretch">
            <article className="h-full bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col gap-2">
              <h2 className="font-label text-label-sm text-outline uppercase">Oynanan Maç</h2>
              <p className="font-mono text-mono-lg text-on-surface tabular-nums">2</p>
            </article>
            <article className="h-full bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col gap-2">
              <h2 className="font-label text-label-sm text-outline uppercase">Galibiyet</h2>
              <p className="font-mono text-mono-lg text-primary tabular-nums">1</p>
            </article>
            <article className="h-full bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col gap-2">
              <h2 className="font-label text-label-sm text-outline uppercase">Beraberlik</h2>
              <p className="font-mono text-mono-lg text-secondary tabular-nums">1</p>
            </article>
            <article className="h-full bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col gap-2">
              <h2 className="font-label text-label-sm text-outline uppercase">Mağlubiyet</h2>
              <p className="font-mono text-mono-lg text-on-surface tabular-nums">0</p>
            </article>
          </section>

          {/* 3-Column Goal & Form Breakdown */}
          <section aria-label="Gol ve saha dağılımı" className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-stretch">
            <article className="h-full bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col justify-between gap-2">
              <h2 className="font-label text-label-sm text-outline uppercase">Gol Dengesi</h2>
              <div className="flex items-baseline justify-between">
                <span className="font-mono text-mono-lg text-on-surface tabular-nums">6 : 2</span>
                <span className="font-mono text-mono-md text-primary tabular-nums">+4 Averaj</span>
              </div>
              <p className="font-body text-body-sm text-outline">Atılan 6 gol · Yenilen 2 gol</p>
            </article>

            <article className="h-full bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col justify-between gap-2">
              <h2 className="font-label text-label-sm text-outline uppercase">Ev / Deplasman</h2>
              <div className="flex flex-col gap-1">
                <div className="flex items-center justify-between">
                  <span className="font-body text-body-sm text-on-surface-variant">Evde</span>
                  <span className="font-mono text-mono-sm text-on-surface tabular-nums">2 Maç · 1 Galibiyet</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="font-body text-body-sm text-on-surface-variant">Deplasmanda</span>
                  <span className="font-mono text-mono-sm text-outline tabular-nums">0 Maç · 0 Galibiyet</span>
                </div>
              </div>
            </article>

            <article className="h-full bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col justify-between gap-2">
              <h2 className="font-label text-label-sm text-outline uppercase">Son Maç Formu</h2>
              <div className="flex items-center gap-2">
                <span className="px-2 py-1 rounded bg-secondary-container text-on-secondary-container font-mono text-mono-sm">B</span>
                <span className="px-2 py-1 rounded bg-primary-container text-on-primary-container font-mono text-mono-sm">G</span>
              </div>
              <p className="font-body text-body-sm text-outline">Yeniden eskiye sıralı</p>
            </article>
          </section>

          {/* Settled Predictions Performance */}
          <section aria-label="Sonuçlandırılmış tahminler" className="bg-surface-container-low border border-outline-variant rounded p-4 flex flex-col gap-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 border-b border-outline-variant">
              <div>
                <h2 className="font-headline text-headline-md text-on-surface">Sonuçlandırılmış Tahminler</h2>
                <p className="font-body text-body-sm text-outline">Modelin doğrulanan son dönem tahmin kayıtları</p>
              </div>
              <span className="font-mono text-mono-md text-primary tabular-nums">İsabet: %74.2 (18/24)</span>
            </div>

            <div className="w-full bg-surface-container-low border border-outline-variant rounded overflow-hidden overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead className="bg-surface-container border-b border-outline-variant">
                  <tr>
                    <th scope="col" className="px-4 py-2.5"><span className="font-label text-label-sm text-outline uppercase">Tarih</span></th>
                    <th scope="col" className="px-4 py-2.5"><span className="font-label text-label-sm text-outline uppercase">Karşılaşma</span></th>
                    <th scope="col" className="px-4 py-2.5"><span className="font-label text-label-sm text-outline uppercase">Tahmin</span></th>
                    <th scope="col" className="px-4 py-2.5"><span className="font-label text-label-sm text-outline uppercase">Skor</span></th>
                    <th scope="col" className="px-4 py-2.5 text-right"><span className="font-label text-label-sm text-outline uppercase">Sonuç</span></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-outline-variant">
                  <tr className="hover:bg-surface-container transition-colors duration-state-change">
                    <td className="px-4 py-3"><span className="font-mono text-mono-sm text-on-surface-variant tabular-nums">20 Kas 2026</span></td>
                    <td className="px-4 py-3"><span className="font-body text-body-md text-on-surface">FC Bayern München — 1. FC Köln</span></td>
                    <td className="px-4 py-3"><span className="font-body text-body-sm text-on-surface-variant">KG Var (1.72)</span></td>
                    <td className="px-4 py-3"><span className="font-mono text-mono-sm text-on-surface tabular-nums">1 - 1</span></td>
                    <td className="px-4 py-3 text-right"><span className="font-label text-label-sm text-primary">Başarılı</span></td>
                  </tr>
                  <tr className="hover:bg-surface-container transition-colors duration-state-change">
                    <td className="px-4 py-3"><span className="font-mono text-mono-sm text-on-surface-variant tabular-nums">15 Kas 2026</span></td>
                    <td className="px-4 py-3"><span className="font-body text-body-md text-on-surface">Borussia Dortmund — VfL Wolfsburg</span></td>
                    <td className="px-4 py-3"><span className="font-body text-body-sm text-on-surface-variant">MS 1 (1.55)</span></td>
                    <td className="px-4 py-3"><span className="font-mono text-mono-sm text-on-surface tabular-nums">3 - 0</span></td>
                    <td className="px-4 py-3 text-right"><span className="font-label text-label-sm text-primary">Başarılı</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          {/* Subtle Footer */}
          <footer className="pt-2 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-outline">
            <span className="font-body text-body-sm">İstatistikler doğrulanmış maç sonuçlarından otomatik hesaplanır.</span>
            <span className="font-mono text-mono-sm tabular-nums">Model v2.4 · Beta</span>
          </footer>
        </main>
      </div>
    </section>
  );
}