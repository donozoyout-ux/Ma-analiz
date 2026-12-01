"use client";

import { useEffect, useId, useState } from "react";
import { formatMatchTime } from "@/lib/matches";

export const domesticLeagues = [
  ["de.bl1", "Bundesliga"], ["en.pl", "Premier League"], ["es.1", "La Liga"],
  ["it.1", "Serie A"], ["fr.1", "Ligue 1"], ["be.1", "Belçika Pro League"], ["tr.1", "Süper Lig"],
] as const;

type Fixture = { league_id: string; fixtures: number | null; status: string };
type Pipeline = { league_id: string; sql_ingest: number; independent_final: string;
  r2_archived: string; source_license: string; last_success: string | null; blocked: string | null };

async function readLeagues<T>(path: string, signal: AbortSignal): Promise<T[]> {
  const response = await fetch(path, { signal, cache: "no-store" });
  if (!response.ok) throw new Error("Kapsam okunamadı");
  const value = await response.json();
  if (!Array.isArray(value?.leagues)) throw new Error("Geçersiz kapsam");
  return value.leagues;
}

export function LeaguePipelineStatus() {
  const heading = useId();
  const [fixture, setFixture] = useState<Fixture[] | null>(null);
  const [pipeline, setPipeline] = useState<Pipeline[] | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 12000);
    let active = true;
    Promise.allSettled([
      readLeagues<Fixture>("/api/v1/archive/r2/fixture-status", controller.signal),
      readLeagues<Pipeline>("/api/v1/match-center/pipeline-status", controller.signal),
    ]).then(([fixtures, stages]) => {
      if (!active) return;
      if (fixtures.status === "fulfilled") setFixture(fixtures.value);
      if (stages.status === "fulfilled") setPipeline(stages.value);
      setLoading(false);
    }).finally(() => clearTimeout(timer));
    return () => { active = false; controller.abort(); clearTimeout(timer); };
  }, []);

  const unknown = loading ? "Okunuyor…" : "Kanıt alınamadı";
  return <section className="card match-list-panel" aria-labelledby={heading}>
    <h2 className="section-title" id={heading}>Liglere göre veri durumu</h2>
    <p className="scope-note">2026–2027 · Fikstürler gelecek 14 günü, SQL son 3 gün ve yarına kadarki kayıtları kapsar. FINAL ve arşiv, son doğrulanabilir örneği gösterir.</p>
    <div className="records-scroll" tabIndex={0} role="region" aria-label="Lig veri zinciri">
      <table className="records-table"><thead><tr>
        {[["", "Lig"], ["FIXTURE_SYNC", "Fikstür eşitleme"], ["SQL_INGEST", "SQL ingest"],
          ["INDEPENDENT_FINAL", "Bağımsız FINAL"], ["R2_ARCHIVED", "R2 arşivi"],
          ["SOURCE_LICENSE", "Kaynak lisansı"], ["LAST_SUCCESS", "Son doğrulama"], ["ERROR_REASON", "Engel veya hata"]]
          .map(([stage,label]) => <th key={label} scope="col" data-stage={stage}>{label}</th>)}
      </tr></thead><tbody>{domesticLeagues.map(([id, name]) => {
        const f = fixture?.find(row => row.league_id === id);
        const p = pipeline?.find(row => row.league_id === id);
        const sync = f?.status === "DOĞRULANDI" && typeof f.fixtures === "number"
          ? `${f.fixtures} maç doğrulandı` : f?.status === "VERİ_YOK" ? "Veri yok"
          : f?.status === "R2_OKUMA_HATASI" ? "R2 okuma hatası" : unknown;
        return <tr key={id}><th scope="row">{name}</th>
          <td>{id === "tr.1" ? "Kaynak engelli" : sync}</td>
          <td>{typeof p?.sql_ingest === "number" ? `${p.sql_ingest} kayıt` : unknown}</td>
          <td>{p?.independent_final === "VERIFIED_SAMPLE" ? "Örnek doğrulandı" : p ? "Gözlenmedi" : unknown}</td>
          <td>{p?.r2_archived === "VERIFIED_SAMPLE" ? "API geri okuması geçti" : p ? "Gözlenmedi" : unknown}</td>
          <td>{id === "tr.1" ? "BLOCKED_SOURCE_LICENSE" : p?.source_license === "FIXTURE_POLICY_CONFIGURED" ? "Fikstür politikası tanımlı" : unknown}</td>
          <td>{p?.last_success ? formatMatchTime(p.last_success) : "—"}</td>
          <td>{id === "tr.1" ? "2026–27 kaynak lisansı engeli"
            : p?.blocked === "EVIDENCE_OR_ARCHIVE_UNAVAILABLE" ? "Kanıt veya arşiv okunamadı"
            : f?.status === "R2_OKUMA_HATASI" ? "Fikstür arşivi okunamadı"
            : p?.blocked === "INDEPENDENT_CHAIN_NOT_CONFIGURED" ? "Bağımsız kaynak zinciri kurulmadı"
            : f?.status === "KAYNAK_ENGELLİ" ? "Fikstür kaynağı engelli" : p ? "—" : unknown}</td></tr>;
      })}</tbody></table>
    </div>
    <p className="scope-note">Football data provided by the Football-Data.org API.</p>
  </section>;
}
