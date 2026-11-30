"use client";

import { useEffect, useState } from "react";
import Link from "next/link";

type ArchiveMatch = {
  id: string;
  date: string;
  home_team: string;
  away_team: string;
  round: string;
  status: string;
  regulation: [number, number] | null;
  verification: string;
  archive_status?: string;
};
type ArchiveResponse = {
  season: string;
  league: string;
  source: string;
  total: number;
  published?: boolean;
  availability?: string;
  page: number;
  page_size: number;
  matches: ArchiveMatch[];
};

const SEASONS = [
  { id: "2024-2025", name: "2024–25" },
  { id: "2025-2026", name: "2025–26" },
  { id: "2026-2027", name: "2026–27" },
  { id: "2027-2028", name: "2027–28" },
];

const LEAGUES = [
  { id: "de.bl1", name: "Bundesliga" },
  { id: "es.1", name: "La Liga" },
  { id: "en.pl", name: "Premier League" },
  { id: "tr.1", name: "Türkiye Süper Lig" },
  { id: "it.1", name: "İtalya Serie A" },
  { id: "fr.1", name: "Fransa Ligue 1" },
  { id: "be.1", name: "Belçika Pro League" },
];

export function R2BundesligaArchive({ initialLeague = "de.bl1", initialSeason = "2024-2025" }: { initialLeague?: string; initialSeason?: string }) {
  const [league, setLeague] = useState(initialLeague);
  const [season, setSeason] = useState(initialSeason);
  const [team, setTeam] = useState("");
  const [scoreStatus, setScoreStatus] = useState("all");
  const [page, setPage] = useState(1);
  const [report, setReport] = useState<ArchiveResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(false);
    setReport(null);
    const params = new URLSearchParams({ league, season, team, score_status: scoreStatus, page: String(page), page_size: "25" });
    const path = "/api/v1/archive/r2/european-leagues";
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
  }, [league, season, team, page, scoreStatus]);

  const total = report?.total ?? 0;
  return <section className="card match-list-panel" aria-label="R2 maç arşivi">
    <div className="list-toolbar">
      <div>
        <strong>{LEAGUES.find(item => item.id === league)?.name} · R2 arşivi</strong>
        {report?.published !== false && <span>{loading ? "Arşiv okunuyor…" : error ? "Arşive ulaşılamıyor" : `${total} ${scoreStatus === "scored" ? "skorlu maç" : scoreStatus === "unscored" ? "skorsuz fikstür" : "maç"} bulundu`}</span>}
      </div>
      <span className="today-chip">OpenFootball · CC0</span>
    </div>
    <div className="filter-grid center-filter-grid">
      <label><span>Lig</span><select aria-label="Arşiv ligi" value={league}
        onChange={event => { const next = event.target.value; setLeague(next); setPage(1); }}>
        {LEAGUES.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label>
        <span>Sezon</span>
        <select aria-label="Arşiv sezonu" value={season}
          onChange={event => { setSeason(event.target.value); setPage(1); }}>
          {SEASONS.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>
      <label>
        <span>Takım ara</span>
        <input aria-label="Arşivde takım ara" placeholder="Takım adı…"
          value={team} onChange={event => { setTeam(event.target.value); setPage(1); }} />
      </label>
    </div>
    <label className="list-toolbar"><span>Kaynak skoru</span>
      <select aria-label="Arşiv skor filtresi" value={scoreStatus}
        onChange={event => { setScoreStatus(event.target.value); setPage(1); }}>
        <option value="all">Tüm fikstürler</option>
        <option value="scored">Skorlu maçlar</option>
        <option value="unscored">Skorsuz fikstürler</option>
      </select>
    </label>
    {report?.published && !loading && !error && <p className="scope-note">R2 arşiv bütünlüğü doğrulandı.</p>}
    {loading ? <p role="status">R2 manifesti ve maç dosyası SHA-256 ile doğrulanıyor…</p> :
     error ? <p role="alert">R2 arşivine erişilemiyor. Dosya doğrulaması veya sunucu bağlantısı başarısız olabilir.</p> :
     report?.published === false ? <p role="status">{report.availability === "BLOCKED_SOURCE_LICENSE"
       ? "Bu sezon için onaylı veri kaynağı bulunmuyor."
       : report.availability === "WAITING_FOR_SOURCE" ? "Sezon fikstürü için onaylı kaynak bekleniyor."
       : "Seçili lig ve sezon henüz arşivlenmedi."}</p> :
     report && report.matches.length === 0 ? <p>Bu filtrede maç bulunamadı.</p> :
     <div className="records-scroll" role="region" tabIndex={0} aria-label="Seçili lig maç sonuçları">
       <table className="records-table stitch-archive-table" role="table">
         <thead><tr><th>Tarih</th><th>Hafta</th><th>Maç</th><th>90 dakika</th><th>Durum</th></tr></thead>
         <tbody role="rowgroup">{report?.matches.map(match => <tr key={match.id} role="row">
           <td role="cell">{match.date}</td>
           <td role="cell">{match.round}</td>
           <td role="cell">{match.home_team} – {match.away_team}<br/>
            <Link className="teams-link" href={{ pathname: "/analysis", query: {
              league, season, day: match.date, home: match.home_team, away: match.away_team,
            } }}>Maç analizi</Link></td>
           <td role="cell">{Array.isArray(match.regulation) && match.regulation.length === 2 ? `${match.regulation[0]} – ${match.regulation[1]}` : "—"}</td>
           <td role="cell">{match.archive_status === "SOURCE_SCORE_REPORTED" ? "Kaynak skoru (teyitsiz)" :
             match.archive_status === "FUTURE_FIXTURE" ? "Gelecek fikstür" : "Kaynakta skor yok"}</td>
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
    <p className="scope-note">Kaynak: OpenFootball · CC0. Skorlar kaynak tarafından bildirildi; bağımsız doğrulama yapılmadı. Oran verisi yoktur. R2 salt okunur; PostgreSQL kullanılmaz.</p>
  </section>;
}
