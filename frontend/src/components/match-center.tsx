"use client";
import { useState } from "react";
import Link from "next/link";
import { CalendarDays, CalendarClock, CheckCircle2, Goal, LayoutGrid, List, Radio, RefreshCw, Search, ShieldCheck } from "lucide-react";
import { type Match, type MatchFilters, formatMatchTime, istanbulDay, matchHref, matchQuery, statusLabel, verifiedScoreText } from "@/lib/matches";
import { useMatchRead } from "@/lib/use-match-read";
import { MatchCard } from "./match-card";
import { BulletinPrediction, inPredictionWindow, useBulletinPredictions } from "./bulletin-prediction";
import { archiveLeagues } from "@/lib/archive-scope";
import { SourceBulletin, type SourceBulletinMode } from "./source-bulletin";

type Page = {items:Match[]; next_cursor:string|null; as_of:string; history_status:string; warnings:string[];
 scope:{scanned:number; limit:number; start_utc:string; end_utc:string}};
const bulletinModes=[{id:"live",label:"Canlı",Icon:Radio},{id:"scheduled",label:"Yaklaşan",Icon:CalendarClock},{id:"finished",label:"Tamamlanan",Icon:CheckCircle2}] as const;
export function MatchCenter({initialSource="all", lockHistory=false}:{initialSource?:MatchFilters["source"]; lockHistory?:boolean}) {
 const defaults:MatchFilters = {day:"",league:"",team:"",status:"",source:initialSource};
 const [filters,setFilters] = useState(defaults), [draft,setDraft] = useState(defaults);
 const [cursors,setCursors] = useState<(string|undefined)[]>([undefined]);
 const [page,setPage] = useState(0), [cards,setCards] = useState(true);
 const [predictionRefresh,setPredictionRefresh] = useState(0);
 const [bulletinMode,setBulletinMode] = useState<SourceBulletinMode>("scheduled");
 const {data,error,refresh} = useMatchRead<Page>(matchQuery(filters,cursors[page]));
 const rows = data && Array.isArray(data.items) ? data.items : null;
 const today = istanbulDay(new Date());
 const displayPredictions = initialSource !== "history";
 const predictionDay = (match:Match) => formatMatchTime(match.start_time) === "Zaman doğrulanmadı" ? "" : istanbulDay(match.start_time);
 const predictions = useBulletinPredictions(displayPredictions ? (rows??[])
  .filter(match=>archiveLeagues.some(league=>league===match.league_id) && inPredictionWindow(predictionDay(match),today))
  .map(predictionDay) : [],predictionRefresh);
 const predictionFor=(match:Match)=>{
  const day=predictionDay(match);
  const league=match.league_id??"";
  return <BulletinPrediction day={day} response={predictions[day]} league={league}
   matchId={match.id} kickoff={match.start_time}
   outsideWindow={!archiveLeagues.some(id=>id===league) || !inPredictionWindow(day,today)}/>;
 };
 const swapKey = `${cards ? "cards" : "table"}-${page}-${filters.day}-${filters.league}-${filters.team}-${filters.status}-${filters.source}-${error ? "error" : rows ? rows.length : "loading"}`;
 const apply = (next:MatchFilters) => {setFilters(next);setDraft(next);setCursors([undefined]);setPage(0);};
 const reload = () => {setCursors([undefined]);setPage(0);setPredictionRefresh(value=>value+1);refresh();};
 return <div className={"explorer-stack match-center"+(initialSource!=="history"?" navy-match-center":"")}>
  {initialSource !== "history" ? <>
    <section className="navy-match-source-area" aria-label="Kaynak bülteni">
     <div className="navy-match-section-intro"><div><span className="navy-match-eyebrow">MAÇLARI KEŞFET</span><h2>Maç akışı</h2><p>Turnuvayı, takımı ve tarihi seç; API tarafından bildirilen kaynak durumunu incele.</p></div><span className="navy-match-source-pill"><ShieldCheck size={15} aria-hidden="true"/> Kaynak bülteni · gecikmeli olabilir</span></div>
     <div className="navy-match-tabs" role="group" aria-label="Maç durumu sekmeleri">
      {bulletinModes.map(({id,label,Icon})=><button key={id} type="button" aria-pressed={bulletinMode===id}
       className={"navy-match-tab"+(bulletinMode===id?" is-active":"")} onClick={()=>setBulletinMode(id)}><Icon size={17} aria-hidden="true"/>{label}</button>)}
     </div>
     <SourceBulletin statusMode={bulletinMode}/>
     <p className="navy-match-source-caution">Bu bölüm canlı yayın veya doğrulanmış oran akışı değildir. Durum ve saatler kaynak verisidir; geçmişte doğrulanmış sonuçları aşağıdaki SQL/R2 kayıtlarında ya da <Link href="/archive">Veri Arşivi'nde</Link> inceleyebilirsin.</p>
    </section>
  </> : <p className="scope-note">Bu bölüm yalnız PostgreSQL ve doğrulanmış R2 arşivini gösterir. Güncel maçlar için <Link href="/matches">Maç Merkezi</Link> sayfasını kullan.</p>}
  <>
  {initialSource!=="history"&&<div className="navy-match-record-intro"><div><span className="navy-match-eyebrow">KAYITLI MAÇLAR</span><h2>PostgreSQL ve doğrulanmış arşiv</h2><p>Kaynak bülteninden farklı olarak yalnız sistemde kayıtlı maçları ve doğrulanmış sonuçları incelersin.</p></div><Link href="/archive">Tüm arşiv <span aria-hidden="true">↗</span></Link></div>}
  <form className="card filter-panel" onSubmit={event=>{event.preventDefault();apply(draft);}}>
   <div className="filter-heading"><span><Search size={17}/> Maçları bul</span><button className="quiet-button" type="button" onClick={()=>apply(defaults)}>Sıfırla</button></div>
   <div className="filter-grid center-filter-grid">
    <label><span>Tarih · Türkiye saati</span><input type="date" min="2000-01-01" max="2100-12-31" value={draft.day} onChange={e=>setDraft({...draft,day:e.target.value})}/></label>
    <label><span>Lig</span><select value={draft.league} onChange={e=>setDraft({...draft,league:e.target.value})}><option value="">Tüm ligler</option><option value="de.bl1">Bundesliga</option><option value="en.pl">Premier League</option><option value="tr.sl">Süper Lig</option><option value="es.ll">La Liga (SQL)</option></select></label>
    <label><span>Takım adı</span><input maxLength={80} placeholder="Takım ara…" value={draft.team} onChange={e=>setDraft({...draft,team:e.target.value})}/></label>
    <label><span>Maç durumu</span><select value={draft.status} onChange={e=>setDraft({...draft,status:e.target.value})}><option value="">Tüm durumlar</option><option value="scheduled">Planlanan</option><option value="in_progress">Devam eden</option><option value="finished">Tamamlanan</option></select></label>
    {!lockHistory && <label><span>Kayıt kapsamı</span><select value={draft.source} onChange={e=>setDraft({...draft,source:e.target.value as MatchFilters["source"]})}><option value="all">Aktif ve tarihsel · tek liste</option><option value="active">Aktif · PostgreSQL</option><option value="history">Tarihsel · doğrulanmış arşiv</option></select></label>}
    <button className="quiet-button center-submit" type="submit"><Search size={16}/> Filtrele</button>
   </div>
  </form>
  <section className="card match-list-panel" aria-label="Maç kayıtları" aria-busy={!data&&!error}>
   <div className="list-toolbar"><div><strong>{filters.source === "history" ? "Doğrulanmış tarihsel maçlar" : "Maç bülteni"}</strong><span>{rows ? `Bu sayfada ${rows.length} maç · ${filters.day ? "Seçili tarih" : filters.source === "history" ? "Son 120 gün" : "Son 31 gün"}` : "Kayıtlar denetleniyor"}</span></div>
    <div className="toolbar-buttons"><button className={`icon-link ${cards?"selected":""}`} aria-label="Kart görünümü" aria-pressed={cards} onClick={()=>setCards(true)}><LayoutGrid size={17}/></button><button className={`icon-link ${!cards?"selected":""}`} aria-label="Tablo görünümü" aria-pressed={!cards} onClick={()=>setCards(false)}><List size={17}/></button><button className="icon-link" aria-label="Maçları yenile" onClick={reload}><RefreshCw size={17}/></button></div>
   </div>
   <div key={swapKey} className="results-swap">{error ? <div className="empty" role="alert"><Goal size={32}/><strong>Maç verisine ulaşılamadı</strong><span>SQL veya doğrulanmış arşiv kaynağı şu an okunamıyor. Sonuç üretilmedi.</span><button className="quiet-button" onClick={reload}>Yeniden dene</button></div>
    : !rows ? <div className="center-loading" role="status"><span>Maç kayıtları yükleniyor…</span><div aria-hidden="true" className="match-cards">{[0,1,2].map(i=><div className="match-skeleton" key={i}/>)}</div></div>
    : rows.length===0 ? <div className="empty"><CalendarDays size={32}/><strong>Bu kapsamda maç bulunamadı</strong><span>{filters.day ? "Başka bir tarih veya kapsam seçebilirsiniz." : filters.source === "history" ? "Son 120 günde bu filtrelere uyan doğrulanmış arşiv kaydı yok. Daha eski bir gün seçebilirsiniz." : "Son 31 günde bu filtrelere uyan doğrulanmış kayıt yok. Daha eski bir gün seçebilirsiniz."}</span>{data?.next_cursor && <span>Arama sınırı nedeniyle sonraki sayfayı da inceleyebilirsiniz.</span>}</div>
    : cards ? <div className="match-cards">{rows.map(match=><MatchCard key={match.id} match={match} prediction={displayPredictions?predictionFor(match):undefined}/>)}</div>
    : <div className="records-scroll" tabIndex={0} role="region" aria-label="Maç ve oran tablosu"><table className="records-table"><caption className="sr-only">Türkiye saatine göre maçlar ve doğrulanmış sonuçlar</caption><thead><tr>{["Başlangıç · TSİ","Karşılaşma","Lig","Doğrulanmış skor","Durum","Kapsam"].map(label=><th scope="col" key={label}>{label}</th>)}{displayPredictions&&<th scope="col">AI Tahmin</th>}</tr></thead><tbody>{rows.map(match=><tr key={match.id}><td>{formatMatchTime(match.start_time)}</td><td><Link className="teams-link" href={matchHref(match)}>{match.home_team}<br/>{match.away_team}</Link></td><td>{match.league_name??"Lig belirtilmedi"}</td><td>{verifiedScoreText(match.result)??"Skor henüz doğrulanmadı"}</td><td>{statusLabel(match.status)}</td><td>{match.storage==="R2"?"Doğrulanmış arşiv":"Aktif kayıt"}<small className="table-secondary">{formatMatchTime(match.last_updated_at??match.result?.verified_at)}</small></td>{displayPredictions&&<td>{predictionFor(match)}</td>}</tr>)}</tbody></table></div>}</div>
  </section>
  {data?.warnings.length ? <div className="center-notice" role="alert">Bazı arşiv kayıtları doğrulanamadığı için gösterilmedi. <button className="quiet-button" onClick={reload}>Yeniden dene</button></div>:null}
  <nav className="match-pagination" aria-label="Maç sayfaları"><button className="quiet-button" disabled={page===0||!rows} onClick={()=>setPage(page-1)}>Önceki</button><span aria-live="polite">Sayfa {page+1}</span><button className="quiet-button" disabled={!rows||!data?.next_cursor} onClick={()=>{setCursors([...cursors.slice(0,page+1),data!.next_cursor!]);setPage(page+1);}}>Sonraki</button></nav>
  <p className="scope-note">{data ? `Okuma zamanı: ${formatMatchTime(data.as_of)} · ` : ""}Saatler Türkiye saatidir. Aktif havuz sınırlıdır; tarih seçilmezse arşivde son 120 gün, diğer kapsamda son 31 gün taranır. Arşivde yalnız bu sayfa için doğrulanan parçalar okunur. Kayıtlar UUID ile tekilleştirilir; arşiv kopyası SQL kaydı henüz temizlenmeden de bulunabilir. Canlı skor garantisi veya otomatik yenileme yoktur.</p>
  <p className="scope-note">Bundesliga kayıtları mevcut kaynak politikalarıyla gösterilir. Premier League ve Süper Lig dahil her ligde yalnız doğrulanmış ve API tarafından sağlanan kayıtlar gösterilir; eksik sezonlar başka liglerle doldurulmaz.</p>
  </>
 </div>;
}
