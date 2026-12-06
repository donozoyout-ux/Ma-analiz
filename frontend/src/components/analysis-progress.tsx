"use client";

import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import css from "./advanced-match-analysis.module.css";

const stages = [
  "Maç verileri hazırlanıyor",
  "Geçmiş maçlar okunuyor",
  "Takım formu hesaplanıyor",
  "Korner ve kart kapsamı kontrol ediliyor",
  "Analiz raporu hazırlanıyor",
];

export function AnalysisProgress({ pending, complete, onCancel, children }: {
  pending: boolean; complete: boolean; onCancel: () => void; children: ReactNode;
}) {
  const [estimate, setEstimate] = useState<number | null>(null);
  const visible = estimate !== null;

  useEffect(() => {
    if (!pending) return;
    const started = performance.now();
    const tick = window.setInterval(() => {
      const elapsed = performance.now() - started;
      if (elapsed >= 180) setEstimate(Math.min(94, Math.floor(7 + 88 * (1 - Math.exp(-elapsed / 2900)))));
    }, 90);
    return () => window.clearInterval(tick);
  }, [pending]);

  useEffect(() => {
    if (pending || !visible) return;
    const dismiss = window.setTimeout(() => setEstimate(null), complete ? 220 : 0);
    return () => window.clearTimeout(dismiss);
  }, [complete, pending, visible]);

  if (!visible || (!pending && !complete)) return complete ? <div className={css.analysisReveal}>{children}</div> : children;
  return <ProgressDialog value={complete ? 100 : estimate} onCancel={onCancel} />;
}

function ProgressDialog({ value, onCancel }: { value: number; onCancel: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const complete = value === 100;
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    return () => element.close();
  }, []);
  const phase = stages[Math.min(stages.length - 1, Math.floor(value / 20))];
  return <dialog ref={dialog} className={css.analysisLoader} aria-label="Analiz yükleniyor"
    onCancel={event => { event.preventDefault(); if (!complete) onCancel(); }}>
    <div className={css.loaderBalls} aria-hidden="true">
      <span>⚽</span><span>⚽</span><span>⚽</span>
    </div>
    <div className={css.loaderRing} role="progressbar" aria-label={complete ? "Analiz tamamlandı" : "Tahmini ilerleme"}
      aria-valuemin={0} aria-valuemax={100} aria-valuenow={value} style={{ "--progress": `${value}%` } as CSSProperties}>
      <strong>%{value}</strong>
    </div>
    <p className={css.loaderLabel}>{complete ? "Tamamlandı" : "Tahmini ilerleme"}</p>
    <p role="status" className={css.loaderStage}>{complete ? "Analiz hazır" : phase}</p>
    {!complete && <button type="button" className={css.loaderCancel} onClick={onCancel}>İptal et</button>}
  </dialog>;
}
