import type { DailyPerformance } from "@/lib/football-summary";

/** Missing days stay missing: a gap is not a zero or an invented result. */
export function PerformanceTrend({ rows, today }: { rows: DailyPerformance[]; today: string }) {
 const start = new Date(`${today}T00:00:00Z`);
 start.setUTCDate(start.getUTCDate() - 29);
 const days = rows.filter(row => row.date >= start.toISOString().slice(0, 10) && row.date <= today
  && Number.isInteger(row.wins) && row.wins >= 0 && Number.isInteger(row.losses) && row.losses >= 0)
  .sort((a, b) => a.date.localeCompare(b.date));
 const maximum = Math.max(1, ...days.map(row => row.wins + row.losses));
 return <figure className="trend-chart">
  <figcaption><span>Günlük sonuç dağılımı</span><span className="trend-legend"><span>Başarılı</span><span>Başarısız</span></span></figcaption>
  <div className="trend-columns" role="list" aria-label="Son 30 gündeki kayıtlı günlük sonuçlar">
   {days.map(row => <div className="trend-day" key={row.date} role="listitem" aria-label={`${row.date}: ${row.wins} başarılı, ${row.losses} başarısız`}>
    <div className="trend-bar-space" aria-hidden="true"><div className="trend-bar" style={{ height: `${100 * (row.wins + row.losses) / maximum}%` }}>
     <span className="trend-loss" style={{ flex: row.losses }}/><span className="trend-win" style={{ flex: row.wins }}/>
    </div></div><span aria-hidden="true">{row.date.slice(8)}.{row.date.slice(5, 7)}</span>
   </div>)}
  </div>
  <p className="scope-note">Yalnızca kayıtlı günler · UTC · Sütun yüksekliği sonuç sayısını gösterir.</p>
 </figure>;
}
