"use client";

import { ChartNoAxesCombined } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";
import css from "./advanced-match-analysis.module.css";

const stages = [
  "Maç verileri hazırlanıyor",
  "Geçmiş maçlar okunuyor",
  "Takım formu hesaplanıyor",
  "Korner verileri değerlendiriliyor",
  "Kart verileri değerlendiriliyor",
  "Analiz modeli çalışıyor",
  "Analiz raporu hazırlanıyor",
];

export function AnalysisProgress({ pending, complete, error, onCancel, onRetry, children }: {
  pending: boolean; complete: boolean; error?: string;
  onCancel: () => void; onRetry: () => void; children: ReactNode;
}) {
  const [estimate, setEstimate] = useState<number | null>(null);
  const finish = useCallback(() => setEstimate(null), []);

  useEffect(() => {
    if (!pending) return;
    setEstimate(0);
    const started = performance.now();
    const tick = window.setInterval(() => {
      const elapsed = performance.now() - started;
      if (elapsed < 180) return;
      setEstimate(Math.min(94, Math.floor(94 * (1 - Math.exp(-(elapsed - 180) / 2900)))));
    }, 90);
    return () => window.clearInterval(tick);
  }, [pending]);

  const active = Boolean(error) || (estimate !== null && (pending || complete));
  return <>
    {!error && children}
    {active && createPortal(
      <AnalysisOverlay value={complete ? 100 : estimate ?? 0} error={error} onCancel={onCancel}
        onRetry={onRetry} onFade={finish} />,
      document.body,
    )}
  </>;
}

function AnalysisOverlay({ value, error, onCancel, onRetry, onFade }: {
  value: number; error?: string; onCancel: () => void; onRetry: () => void; onFade: () => void;
}) {
  const overlay = useRef<HTMLElement>(null);
  const retry = useRef<HTMLButtonElement>(null);
  const complete = value === 100 && !error;

  useEffect(() => {
    const element = overlay.current;
    if (!element) return;
    const focused = document.activeElement;
    const background = Array.from(document.body.children).filter(
      (node): node is HTMLElement => node instanceof HTMLElement && node !== element && !node.inert,
    );
    const scrolling = [document.documentElement, document.body];
    const overflow = scrolling.map(node => node.style.overflow);
    for (const node of background) node.inert = true;
    for (const node of scrolling) node.style.overflow = "hidden";
    element.focus({ preventScroll: true });

    return () => {
      for (const node of background) node.inert = false;
      scrolling.forEach((node, index) => { node.style.overflow = overflow[index]; });
      if (focused instanceof HTMLElement && focused.isConnected) focused.focus({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    if (error) retry.current?.focus({ preventScroll: true });
  }, [error]);

  useEffect(() => {
    if (!complete) return;
    const animations = overlay.current?.getAnimations() ?? [];
    let mounted = true;
    void Promise.allSettled(animations.map(animation => animation.finished)).then(() => {
      if (mounted) onFade();
    });
    return () => { mounted = false; };
  }, [complete, onFade]);

  const phase = stages[Math.min(stages.length - 1, Math.floor(value * stages.length / 100))];
  return <section ref={overlay} className={css.analysisLoader} aria-label="Maç analizi" tabIndex={-1}
    data-phase={error ? "error" : complete ? "complete" : "pending"}
    onKeyDown={event => { if (event.key === "Escape" && !complete) onCancel(); }}>
    <div className={css.loaderBrand}><span><ChartNoAxesCombined size={24} aria-hidden="true" /></span> MAÇ ANALİSTİ</div>
    {error ? <div className={css.loaderContent}>
      <div role="alert" className={css.loaderError}>
        <h2>Analiz açılamadı</h2>
        <p>{error}</p>
      </div>
      <div className={css.loaderActions}>
        <button ref={retry} type="button" onClick={onRetry}>Yeniden dene</button>
        <button type="button" onClick={onCancel}>Geri dön</button>
      </div>
    </div> : <div className={css.loaderContent}>
      <div className={css.loaderInstrument}>
        <div className={css.loaderBalls} aria-hidden="true">
          <span>⚽</span><span>⚽</span><span>⚽</span>
        </div>
        <div className={css.loaderRing} role="progressbar" aria-label={complete ? "Analiz tamamlandı" : "Tahmini ilerleme"}
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={value} style={{ "--progress": `${value}%` } as CSSProperties}>
          <strong>{value}<small>%</small></strong>
        </div>
      </div>
      <p className={css.loaderLabel}>{complete ? "Tamamlandı" : "Tahmini ilerleme"}</p>
      <p role="status" className={css.loaderStage}>{complete ? "Analiz hazır" : phase}</p>
      {!complete && <button type="button" className={css.loaderCancel} onClick={onCancel}>İptal et</button>}
    </div>}
  </section>;
}
