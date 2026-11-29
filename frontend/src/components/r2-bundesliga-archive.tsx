"use client";

import { useEffect, useState } from "react";

type ArchiveMatch = {
  id: string;
  date: string;
  home_team: string;
  away_team: string;
  round: string;
  status: string;
  regulation: [number, number] | null;
  verification: string;
};
type ArchiveResponse = {
  season: string;
  league: string;
  source: string;
  total: number;
  page: number;
  page_size: number;
  matches: ArchiveMatch[];
};

const SEASONS = [
  { id: "2024-2025", name: "2024–25" },
  { id: "2025-2026", name: "2025–26" },
  { id: "2026-2027", name: "2026–27 · 28 Kasım'a kadar" },
];

const LEAGUES = [
  { id: "de.bl1", name: "Bundesliga" },
  { id: "es.1", name: "La Liga" },
  { id: "en.pl", name: "Premier League" },
  { id: "tr.1", name: "Türkiye Süper Lig" },
];

export function R2BundesligaArchive() {
  const [league, setLeague] = useState("de.bl1");
  const [season, setSeason] = useState("2024-2025");
  const [team, setTeam] = useState("");
  const [scoredOnly, setScoredOnly] = useState(false);
  const [page, setPage] = useState(1);
  const [report, setReport] = useState<ArchiveResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(false);
    setReport(null);
    const params = new URLSearchParams({ season, team, page: String(page), page_size: "25" });
    if (league === "es.1" || league === "en.pl") params.set("league", league);
    if (league === "tr.1") params.set("scored_only", String(scoredOnly));
    const path = league === "tr.1" ? "/api/v1/archive/r2/turkey" : league === "de.bl1" ? "/api/v1/archive/r2/bundesliga" : "/api/v1/archive/r2/es-en";
    fetch(`${path}?${params}`, {
      cache: "no-store", signal: controller.signal,
    })
      .then(response => {
        if (!response.ok) throw new Error("R2 archive unavailable");
        return response.json() as Promise<ArchiveResponse>;
      })
      .then(data => {
        if (data.season !== season || data.league !== league ||
            data.source !== "R2" || !Array.isArray(data.matches)) {
          throw new Error("Invalid R2 archive");
        }
        if (!controller.signal.aborted) setReport(data);
      })
      .catch(() => { if (!controller.signal.aborted) setError(true); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [league, season, team, page, scoredOnly]);

  const total = report?.total ?? 0;
  return <section className="card match-list-panel" aria-label="Dört lig R2 maç arşivi">
    <div className="list-toolbar">
      <div>
        <strong>{LEAGUES.find(item => item.id === league)?.name} · Doğrulanmış R2 arşivi</strong>
        <span>{loading ? "Arşiv okunuyor…" : error ? "Arşive ulaşılamıyor" : `${total} ${league === "tr.1" && scoredOnly ? "skoru bulunan maç" : "maç"} bulundu`}</span>
      </div>
      <span className="today-chip">OpenFootball · CC0</span>
    </div>
    <div className="filter-grid center-filter-grid">
      <label><span>Lig</span><select aria-label="Arşiv ligi" value={league}
        onChange={event => { const next = event.target.value; setLeague(next); setScoredOnly(next === "tr.1"); if (next === "tr.1" && season === "2026-2027") setSeason("2024-2025"); setPage(1); }}>
        {LEAGUES.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label>
        <span>Sezon</span>
        <select aria-label="Arşiv sezonu" value={season}
          onChange={event => { setSeason(event.target.value); setPage(1); }}>
          {SEASONS.filter(item => league !== "tr.1" || item.id !== "2026-2027").map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>
      <label>
        <span>Takım ara</span>
        <input aria-label="Arşivde takım ara" placeholder="Takım adı…"
          value={team} onChange={event => { setTeam(event.target.value); setPage(1); }} />
      </label>
    </div>
    {league === "tr.1" && <div className="list-toolbar" role="group" aria-label="Süper Lig skor görünümü">
      <label style={{display: "inline-flex", alignItems: "center", gap: 8, cursor: "pointer"}}>
        <input type="checkbox" aria-label="Yalnızca kaynak skoru bulunan maçlar" checked={scoredOnly}
          onChange={event => { setScoredOnly(event.target.checked); setPage(1); }} />
        <strong>Skoru olan maçları göster</strong>
      </label>
      <span>2024–25: 338/342 · 2025–26: 90/306 kaynak skoru</span>
    </div>}
    {league === "tr.1" && season === "2025-2026" && <p className="scope-note">2025–26 arşivinde 216 fikstürün kaynak skoru yok. Tüm maçları görmek için filtreyi kapatabilirsin. Skorlar bağımsız doğrulanmış sonuç değildir.</p>}
    {loading ? <p role="status">R2 manifesti ve maç dosyası SHA-256 ile doğrulanıyor…</p> :
     error ? <p role="alert">R2 arşivine erişilemiyor. Dosya doğrulaması veya sunucu bağlantısı başarısız olabilir.</p> :
     report && report.matches.length === 0 ? <p>Bu filtrede maç bulunamadı.</p> :
     <div className="records-scroll" role="region" tabIndex={0} aria-label="Seçili lig maç sonuçları">
       <table className="records-table">
         <thead><tr><th>Tarih</th><th>Hafta</th><th>Maç</th><th>90 dakika</th><th>Durum</th></tr></thead>
         <tbody>{report?.matches.map(match => <tr key={match.id}>
           <td>{match.date}</td>
           <td>{match.round}</td>
           <td>{match.home_team} – {match.away_team}</td>
           <td>{Array.isArray(match.regulation) && match.regulation.length === 2 ? `${match.regulation[0]} – ${match.regulation[1]}` : "—"}</td>
           <td>{Array.isArray(match.regulation) && match.regulation.length === 2 ? "Kaynak skoru (teyitsiz)" : "Kaynakta skor yok"}</td>
         </tr>)}</tbody>
       </table>
     </div>}
    {!error && !loading && total > 25 && <div className="list-toolbar">
      <button type="button" className="quiet-button" disabled={page <= 1}
        onClick={() => setPage(current => current - 1)}>Önceki</button>
      <span>Sayfa {page} / {Math.ceil(total / 25)}</span>
      <button type="button" className="quiet-button" disabled={page * 25 >= total}
        onClick={() => setPage(current => current + 1)}>Sonraki</button>
    </div>}
    <p className="scope-note">Kaynak: OpenFootball · CC0. Skorlar kaynak tarafından bildirildi; bağımsız doğrulama yapılmadı. Süper Lig 2025–26 kaynağında 306 fikstürden yalnızca 90 kaynak skoru vardır. Oran verisi yoktur. R2 salt okunur; PostgreSQL kullanılmaz.</p>
  </section>;
}
