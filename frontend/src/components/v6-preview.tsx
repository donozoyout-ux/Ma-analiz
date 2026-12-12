"use client";
import { useEffect,useState } from "react";
import { acceptsV6Summary } from "@/lib/v6-contract";
import { AnalysisProgress } from "./analysis-progress";
import { MatchBanner,MatchDashboard } from "./advanced-match-dashboard";
import css from "./v6-preview.module.css";
import type { TeamProfile } from "./team-analysis-card";
type Rating={elo:number;power:number;matches:number};
type RatedTeam=TeamProfile & {rating?:Rating|null};
type Bot={model:string;sections:Record<string,{evidence_id:string;text:string}[]>};
type Hybrid={status:string;model?:string;probabilities:number[]|null;labels?:string[];team_samples?:number[];league_samples?:number;uncertainty?:string;basis?:string};
type Diagnostic={eligible:boolean;teams:{league:string|null;matches:number;cup_matches:number;reasons:string[]}[];reasons:string[]};
type Fixture={kickoff?:string|null;fixture_status?:string;europe_diagnostics?:Diagnostic;europe_elo?:{home:number;away:number;cup_samples:number[];status:string}|null;hybrid?:Record<string,Hybrid>;id:string;date:string;competition:string;teams:[RatedTeam,RatedTeam];bot:Record<string,Bot>};
type Market={matches:number;log_loss:number;brier:number;accuracy:number};
type Contest={validation_selected:string|null;selected_for_preview:string|null;decision:string;equal_samples:boolean;validation:Record<string,Market>;holdout:Record<string,Market>};
type CupTest={eligible_samples:number;holdout_start?:string;selected:string|null;decision:string;holdout:Record<string,Market>};
type ListedFixture=Pick<Fixture,"id"|"date"|"competition"|"kickoff"> & {teams:[{team:string},{team:string}]};
type Data={summary:{day?:string;first_day?:string;last_day?:string;publication_status?:string;archive_inputs?:{cc0_rows:number;duplicates:number;score_or_identity_conflicts:number;technical_licences:string[]};bulletin_issues?:{league_id:string;reason:string}[];sql_coverage?:{status:string;active_matches:number|null};archive_sha256?:string;archive_coverage?:Record<string,number>;missing?:{fixture_id:string;team:string;status:string;windows:Record<string,boolean>}[];blockers?:string[];european_test?:CupTest;europe?:{cup_rows:number;matched:number;league_strength?:Record<string,{matches:number;coefficient:number|null}>;edges:{leagues:string[];matches:number;eligible:boolean}[]};ledger?:{predictions:number;settled:number;pending:number;markets?:Record<string,Market>};model_tournament?:{status:string;validation_start?:string;holdout_start?:string;markets:Record<string,Contest>};calibration?:{status:string;factor:number;holdout_start?:string;markets:Record<string,Market>;baseline:Record<string,Market>};cross_league:{status:string;pairs:{leagues:string[];matches:number;first_league_result_share:number|null}[]};status:string;rows:number;slots:number;publishable:boolean;production:string;full_coverage:Record<string,number>;ranking:Record<string,{team:string;elo:number;matches:number}[]>;backtest?:Record<string,{mode:string;evaluated:number;trained:number;log_loss:number|null;brier:number|null}>};fixtures:ListedFixture[]};
const reasons:Record<string,string>={IDENTITY_MISSING:"Takım kimliği eksik",TOTAL_HISTORY_SHORT:"Toplam maç geçmişi yetersiz",CUP_HISTORY_SHORT:"En az 5 kupa maçı gerekli",SAME_LEAGUE:"Aynı yerel lig",LEAGUE_CONNECTION_SHORT:"Lig bağlantısı yetersiz",CUP_MODEL_NOT_VALIDATED:"Avrupa kupası modeli bu kategori için doğrulanmadı",INCOMPARABLE_LEAGUES_OR_IDENTITY:"Ligler veya takım kimlikleri karşılaştırılamıyor",INSUFFICIENT_DATA:"Veri örneklemi yetersiz",MODEL_UNAVAILABLE:"Model kullanılamıyor",MODEL_PUBLICATION_THRESHOLD_NOT_MET:"Model yayın eşiğini geçmedi"};
const label=(s:string)=>reasons[s]??"Veri veya model kontrolü tamamlanmadı";
const sections=["Genel Bakış","Maç Merkezi","Maç Analisti","Model ve Öğrenme","Tahmin Performansı","Veri Arşivi","Sistem"] as const;
type Section=typeof sections[number];
const tr=(n:number)=>n.toLocaleString("tr-TR");
const marketNames:Record<string,string>={"1X2":"Maç sonucu",OVER_2_5:"2,5 gol alt/üst",BTTS:"Karşılıklı gol","CORNERS_OVER_9.5":"9,5 korner alt/üst","YELLOW_CARDS_OVER_3.5":"3,5 sarı kart alt/üst","RED_CARDS_OVER_0.5":"Kırmızı kart"};
const marketName=(s:string)=>marketNames[s]??s;
const leagues:Record<string,string>={"de.bl1":"Bundesliga","en.pl":"Premier League","es.1":"La Liga","it.1":"Serie A","fr.1":"Ligue 1","be.1":"Belçika Pro League","tr.1":"Süper Lig","pt.1":"Portekiz","nl.1":"Hollanda","sco.1":"İskoçya","uefa.cl":"Şampiyonlar Ligi","uefa.el":"Avrupa Ligi","uefa.ecl":"Konferans Ligi"};
const leagueName=(s:string)=>leagues[s]??s;
const bulletinIssues:Record<string,string>={
 SOURCE_DATES_EXHAUSTED:"Kaynakta bu tarihe kadar fikstür bulunmuyor",
 BLOCKED_SOURCE_LICENSE:"Kaynak lisansı kapsamında kapalı",
 ARCHIVE_PARTITION_UNAVAILABLE:"R2 günlük arşivi kullanılamıyor",
 PINNED_SOURCE_UNAVAILABLE:"Fikstür kaynağı kullanılamıyor",
 OPENLIGADB_UNAVAILABLE:"OpenLigaDB kullanılamıyor",
 TIMED_SOURCE_UNAVAILABLE:"Başlama saati kaynağı kullanılamıyor",
};
function Metric({name,value,note}:{name:string;value:string|number;note?:string}){return <article className={css.metric}><span>{name}</span><strong>{typeof value==="number"?tr(value):value}</strong>{note&&<small>{note}</small>}</article>}
function Results({items}:{items:Record<string,Market>}){return <div className={css.scroll}><table><thead><tr><th>Model / kategori</th><th>Maç</th><th>Log Loss</th><th>Brier</th><th>Doğruluk</th></tr></thead><tbody>{Object.entries(items).map(([k,m])=><tr key={k}><td>{marketName(k)}</td><td>{tr(m.matches)}</td><td>{m.log_loss.toFixed(4)}</td><td>{m.brier.toFixed(4)}</td><td>{(100*m.accuracy).toFixed(1)}%</td></tr>)}</tbody></table>{!Object.keys(items).length&&<p>Ölçülmüş sonuç yok.</p>}</div>}
async function readV6(params: URLSearchParams, signal: AbortSignal) {
 const deadline = Date.now() + 300_000;
 while (Date.now() < deadline) {
  const response = await fetch("/api/v1/v6-preview?" + params, {cache:"no-store", signal});
  const body = await response.json().catch(() => null);
  if (response.status === 202 && body?.status === "V6_VERIFYING_R2") {
   await new Promise<void>(resolve => setTimeout(resolve, 3000));
   signal.throwIfAborted();
   continue;
  }
  if (!response.ok || !body) {
   if (body?.detail === "V6_R2_UNAVAILABLE") throw Error("R2 bağlantısı veya arşiv doğrulaması başarısız");
   if (body?.detail === "V6_FIXTURE_UNAVAILABLE") throw Error("Maç güncel bültende bulunamadı");
   throw Error("V6.0 veri isteği başarısız (" + response.status + ")");
  }
  return body;
 }
 throw Error("R2 doğrulaması zaman aşımına uğradı");
}

export function V6Preview({local,initialSection="Genel Bakış"}: {local:boolean;initialSection?:Section}){
 const [data,setData]=useState<Data>();const [selected,setSelected]=useState("");const [error,setError]=useState("");
 const [section,setSection]=useState<Section>(initialSection);
 const [size,setSize]=useState<5|10|20>(5);
 const [rankLeague,setRankLeague]=useState("de.bl1");
 const [filter,setFilter]=useState("");const [competition,setCompetition]=useState("");
 const [attempt,setAttempt]=useState(0);
 const [day,setDay]=useState("");
 const [analysis,setAnalysis]=useState<Fixture>();
 const [analysisError,setAnalysisError]=useState("");
 const [analysisAttempt,setAnalysisAttempt]=useState(0);
 useEffect(()=>{
  const controller=new AbortController();
  readV6(new URLSearchParams(day ? {day} : undefined),controller.signal).then((d:Data)=>{
   if(!acceptsV6Summary(d.summary,local) || !Array.isArray(d.fixtures)) throw Error("V6.0 kaynak doğrulaması başarısız");
   if(!controller.signal.aborted) setData(d);
  }).catch(e=>{if(!controller.signal.aborted)setError(String(e.message));});
  return()=>controller.abort();
 },[attempt,day,local]);
 useEffect(()=>{
  if(local||!selected||!data?.summary.day) return;
  const controller=new AbortController();
  readV6(new URLSearchParams({day:data.summary.day,fixture_id:selected}),controller.signal)
   .then(result=>{
    if(result.status!=="VERIFIED_R2_MATCH_ANALYSIS" || result.fixture?.id!==selected)
     throw Error("Maç analizi doğrulanamadı");
    if(!controller.signal.aborted)setAnalysis(result.fixture);
   }).catch(e=>{if(!controller.signal.aborted)setAnalysisError(String(e.message));});
  return()=>controller.abort();
 },[analysisAttempt,data?.summary.day,local,selected]);
 useEffect(()=>{
  if(local||data?.summary.status!=="V6_BULLETIN_READY"||attempt>=3||error) return;
  const timer=window.setTimeout(()=>setAttempt(v=>v+1),8000);
  return()=>window.clearTimeout(timer);
 },[local,data?.summary.status,attempt,error]);
 const fixture=local ? data?.fixtures.find(f=>f.id===selected) as Fixture|undefined : analysis?.id===selected ? analysis : undefined;
 const s=data?.summary;
 const archiveReady=!!s&&s.status!=="V6_BULLETIN_READY";
 const rankings=s?.ranking??{};
 const rankKey=rankLeague in rankings?rankLeague:Object.keys(rankings)[0]??"";
 const list=data?.fixtures.filter(f=>(!competition||f.competition===competition)&&f.teams.some(t=>t.team.toLocaleLowerCase("tr-TR").includes(filter.toLocaleLowerCase("tr-TR"))))??[];
 const selectMatch=(id:string)=>{
  if(id===selected) return;
  setAnalysis(undefined);setAnalysisError("");setSelected(id);
 };
 const openMatch=(id:string)=>{selectMatch(id);setSection("Maç Analisti");};
 const retryAnalysis=()=>{setAnalysisError("");setAnalysisAttempt(v=>v+1);};
 const cancelAnalysis=()=>{selectMatch("");setSection("Maç Merkezi");};
 const changeDay=(value:string)=>{
  setDay(value);setData(undefined);setError("");setAttempt(0);selectMatch("");
 };
 const matchList=(limit?:number)=><div className={css.matches}>{list.slice(0,limit??list.length).map(f=><button key={f.id} className={css.match} onClick={()=>openMatch(f.id)}><small>{leagueName(f.competition)} · {f.date}</small><span className={css.teams}>{f.teams.map((t,i)=><span key={i}><b className={css.initial}>{t.team.slice(0,2).toUpperCase()}</b>{t.team}</span>)}</span><span className={css.matchAction}>Analizi aç ›</span></button>)}{!list.length&&<p>Filtreye uygun maç bulunamadı.</p>}</div>;
 return <div className={css.page}>
 <header className={css.hero}><div><span className={css.eyebrow}>MAÇ ANALİSTİ / V6.0</span><h1>{section}</h1></div><span className={css.status}>{local?"Yerel önizleme":"Salt okunur"}</span></header>
 <nav className={css.nav} aria-label="V6.0 ekranları">{sections.map(name=><button key={name} aria-current={section===name?"page":undefined} onClick={()=>setSection(name)}>{name}</button>)}</nav>
 {local&&<p className={css.notice}>Kaynak bildirimli arşiv önizlemesi</p>}
 {!local&&s?.bulletin_issues?.length ? <p className={css.notice} role="status">Günlük bülten bazı kaynaklarda eksik. Ayrıntılar Sistem ekranında.</p> : null}
 {error&&<div role="alert" className={css.panel}><p>{error}</p><button className={css.action} onClick={()=>{setError("");setAttempt(v=>v+1)}}>Yeniden dene</button></div>}
 {!data&&!error&&<p role="status">Günlük bülten hazırlanıyor…</p>}
 {data&&s&&<>
 {!archiveReady&&<div className={css.notice} role="status">Bülten hazır. Arşiv özeti henüz doğrulanmadı; maçları inceleyebilirsiniz. <button className={css.action} onClick={()=>setAttempt(v=>v+1)}>Arşiv durumunu yenile</button></div>}
 {section==="Genel Bakış"&&<><div className={css.kpis}><Metric name="Birleşik arşiv" value={archiveReady?s.rows:"—"} note={local?"Yerel maç kaydı":"Tekilleştirilmiş maç kaydı"}/><Metric name="Bülten" value={data.fixtures.length} note={tr(s.slots)+" takım katılımı"}/><Metric name="Tahmin kayıtları" value={s.ledger?.predictions??"—"}/><Metric name="Ölçülen tahmin" value={s.ledger?.settled??"—"}/></div><section className={css.panel}><div className={css.heading}><h2>{local?"Arşivdeki bülten":"Günlük bülten"}</h2><button className={css.action} onClick={()=>setSection("Maç Merkezi")}>Tüm maçlar</button></div>{matchList(6)}</section>{local&&<section className={css.panel}><h2>Teknik veri kapsamı</h2>{[5,10,20].map(n=><div className={css.coverage} key={n}><span>Son {n} maç · tam kapsam</span><b>{s.full_coverage?.["full_"+n]??"—"} / {s.slots}</b><meter min={0} max={Math.max(1,s.slots)} value={s.full_coverage?.["full_"+n]??0}/></div>)}</section>}</>}
 {section==="Maç Merkezi"&&<section className={css.panel}><h2>Maç bülteni</h2><div className={css.filters}>{!local&&<input aria-label="Bülten tarihi" type="date" min={s.first_day} max={s.last_day} value={s.day??""} onChange={e=>changeDay(e.target.value)}/>}<input aria-label="Takım ara" placeholder="Takım ara…" value={filter} onChange={e=>setFilter(e.target.value)}/><select aria-label="Lig filtresi" value={competition} onChange={e=>setCompetition(e.target.value)}><option value="">Tüm ligler</option>{[...new Set(data.fixtures.map(f=>f.competition))].sort().map(l=><option key={l} value={l}>{leagueName(l)}</option>)}</select></div><p>{list.length} maç · {s.day??"Arşiv bülteni"}</p>{matchList()}</section>}
 {section==="Maç Analisti"&&<AnalysisProgress pending={!local&&!!selected&&!fixture&&!analysisError}
 complete={!local&&!!fixture} error={analysisError} onRetry={retryAnalysis} onCancel={cancelAnalysis}><section className={css.panel}><label>Maç seç <select aria-label="Maç seç" value={selected} onChange={e=>selectMatch(e.target.value)}><option value="">Maç seç</option>{data.fixtures.map(f=><option key={f.id} value={f.id}>{f.date} · {f.teams.map(t=>t.team).join(" – ")}</option>)}</select></label></section>{fixture&&<><MatchBanner teams={[fixture.teams[0].team,fixture.teams[1].team]} context={leagueName(fixture.competition)} kickoff={fixture.kickoff?new Date(fixture.kickoff).toLocaleString("tr-TR",{timeZone:"Europe/Istanbul"}):fixture.date}/><div className={css.kpis}>{fixture.teams.map(t=><Metric key={t.team} name={t.team+" · lig içi Elo"} value={t.rating?.elo??"—"} note={t.rating?tr(t.rating.matches)+" maç":"Yetersiz veri"}/>)}</div><section className={css.panel}><h2>Tahmin kapsamı</h2><p>Farklı liglerin yerel Elo puanları doğrudan karşılaştırılmaz. Tahminler kesin sonuç değildir.</p>{fixture.europe_elo&&<p>Ortak Avrupa Elo: {fixture.europe_elo.home} / {fixture.europe_elo.away} · deneysel</p>}{Object.entries(fixture.hybrid??{}).map(([market,m])=><div className={css.hybridRow} key={market}><strong>{marketName(market)} · {m.model??"—"}</strong>{m.probabilities?<><div className={css.probabilities}>{m.probabilities.map((v,i)=><div key={i}><span>{({HOME:"Ev sahibi",DRAW:"Beraberlik",AWAY:"Deplasman",NO:"Hayır / Alt",YES:"Evet / Üst"} as Record<string,string>)[m.labels?.[i]??""]??"—"} %{(100*v).toFixed(1)}</span><meter min={0} max={1} value={v}/></div>)}</div><small>Örneklem: {m.team_samples?.join(" / ")} · {m.basis==="LEAGUE_FREQUENCY"?"Lig sıklığı, takıma özel değil":"Geçmiş performans"} · Bağımsız zaman kanıtı eksik</small></>:<p>{label(m.status)}</p>}</div>)}{!Object.keys(fixture.hybrid??{}).length&&<p>Güncel tahmin kapsamı yok.</p>}{fixture.europe_diagnostics&&<details><summary>Avrupa kupa veri kapsamı</summary>{fixture.europe_diagnostics.teams.map((t,i)=><p key={i}>{fixture.teams[i].team}: {t.matches} toplam · {t.cup_matches} kupa · {t.reasons.map(label).join("; ")||"Takım eşiği geçti"}</p>)}{fixture.europe_diagnostics.reasons.map(x=><p key={x}>{label(x)}</p>)}</details>}</section><MatchDashboard key={fixture.id} teams={fixture.teams} sourceReported selectedSize={size} onSizeChange={setSize} commentary={fixture.bot?.[String(size)]} scores={fixture.teams.every(t=>t.rating)?[fixture.teams[0].rating!.power,fixture.teams[1].rating!.power]:undefined} advantage="Lig içi Elo gücü"/></>}</AnalysisProgress>}
 {section==="Model ve Öğrenme"&&<><section className={css.panel}><h2>Lig içi takım gücü</h2><select aria-label="Elo ligi" value={rankKey} onChange={e=>setRankLeague(e.target.value)}>{Object.keys(rankings).map(l=><option key={l} value={l}>{leagueName(l)}</option>)}</select><p>Geçmiş arşivde bulunan takımlar; güncel lig üyeliği listesi değildir.</p>{!Object.keys(rankings).length&&<p>Takım sıralaması henüz erişilebilir değil.</p>}<ol className={css.ranking}>{rankings[rankKey]?.map((t,i)=><li key={i}><span className={css.rank}>{i+1}</span><div><strong>{t.team}</strong><small>{tr(t.matches)} maç</small><meter min={1000} max={2200} value={Math.max(1000,Math.min(2200,t.elo))}/></div><b>{tr(t.elo)}</b></li>)}</ol></section><section className={css.panel}><h2>Model ve Öğrenme</h2><p>Elo, Poisson ve Dixon–Coles geçmiş verilerle değerlendirilir. Model değişimleri test ve yayın eşiklerine bağlıdır; harici yapay zekâ kullanılmaz.</p>{!s.model_tournament&&!s.calibration&&<p>Model ölçümleri henüz erişilebilir değil.</p>}</section>{s.calibration&&<section className={css.panel}><h2>Kronolojik kalibrasyon</h2><p>Test başlangıcı: {s.calibration.holdout_start??"—"} · Gol katsayısı: {s.calibration.factor}</p><Results items={s.calibration.markets}/></section>}{s.model_tournament&&<section className={css.panel}><h2>Model karşılaştırması</h2><p>Seçim: {s.model_tournament.validation_start??"—"} · Nihai test: {s.model_tournament.holdout_start??"—"}</p>{Object.entries(s.model_tournament.markets).map(([k,c])=><details key={k}><summary>{marketName(k)} · {c.validation_selected??"—"} · {c.decision==="EXPERIMENTAL_CANDIDATE"?"Deneysel aday geçti":"Temel model / yetersiz"}</summary><Results items={c.holdout}/></details>)}</section>}{s.european_test&&<section className={css.panel}><h2>Avrupa kupası testi</h2><p>{tr(s.european_test.eligible_samples)} uygun maç · {s.european_test.selected??"—"} · {s.european_test.decision==="EXPERIMENTAL_CANDIDATE"?"Deneysel aday geçti":"Test eşiği geçilmedi"}</p><Results items={s.european_test.holdout}/><details><summary>Lig bağlantıları</summary>{s.europe?.edges.map(e=><p key={e.leagues.join("/")}>{e.leagues.map(leagueName).join(" / ")} · {e.matches} maç · {e.eligible?"Eşik geçti":"Yetersiz"}</p>)}</details></section>}</>}
 {section==="Tahmin Performansı"&&<><div className={css.kpis}><Metric name="Kaydedilen" value={s.ledger?.predictions??"—"}/><Metric name="Sonuçlandırılan" value={s.ledger?.settled??"—"}/><Metric name="Bekleyen" value={s.ledger?.pending??"—"}/></div><section className={css.panel}><h2>Maç sonrası ölçüm</h2><p>{local?"Yerel tahmin defteri":"Üretim tahmin defteri bu yayında erişilebilir değil."}</p><Results items={s.ledger?.markets??{}}/></section>{!local&&s.model_tournament&&<section className={css.panel}><h2>Geçmiş model değerlendirmesi</h2><p>Test dönemi {s.model_tournament.holdout_start??"—"} tarihinde başlıyor. Bu bölüm tarihsel model ölçümlerini gösterir.</p>{Object.entries(s.model_tournament.markets).map(([market, contest])=><details key={market}><summary>{marketName(market)}</summary><Results items={contest.holdout}/></details>)}</section>}</>}
 {section==="Veri Arşivi"&&<><div className={css.kpis}><Metric name="Arşivdeki maç" value={archiveReady?s.rows:"—"}/><Metric name="Kupa arşivi" value={s.europe?.cup_rows??"—"}/><Metric name="Eşleşen kupa maçı" value={s.europe?.matched??"—"}/></div><section className={css.panel}><h2>Arşiv kapsamı</h2>{s.archive_inputs&&<p>{tr(s.archive_inputs.cc0_rows)} CC0 maç · {tr(s.archive_inputs.duplicates)} çakışan kayıt tekilleştirildi · {tr(s.archive_inputs.score_or_identity_conflicts)} kaynak uyuşmazlığı. Teknik istatistik kaynağı ve lisansı: Bzzoiro / {s.archive_inputs.technical_licences.join(", ")||"veri yok"}.</p>}{Object.entries(s.archive_coverage??{}).map(([k,n])=><div className={css.coverage} key={k}><span>{({score:"Skor",corners:"Korner",yellow_cards:"Sarı kart",red_cards:"Kırmızı kart",first_half_corners:"İlk yarı korner"} as Record<string,string>)[k]??k}</span><b>{tr(n)} / {tr(s.rows)}</b><meter min={0} max={Math.max(1,s.rows)} value={n}/></div>)}<p className={css.hash}>SHA-256: {s.archive_sha256??"—"}</p></section>{local&&<section className={css.panel}><h2>Eksik takım kapsamı</h2><div className={css.scroll}><table><thead><tr><th>Takım</th><th>5 maç</th><th>10 maç</th><th>20 maç</th></tr></thead><tbody>{s.missing?.map((m,i)=><tr key={i}><td>{m.team}</td>{[5,10,20].map(n=><td key={n}>{m.windows[String(n)]?"Tam":"Eksik"}</td>)}</tr>)}</tbody></table></div></section>}</>}
 {section==="Sistem"&&<><section className={css.panel}><h2>Yayın kontrolleri</h2><p>{local?"Model testleri deneysel.":archiveReady?"R2 arşiv bütünlüğü doğrulandı. Model yayın eşiği için gereken bağımsız zaman kanıtı bulunmuyor.":"Bülten hazır; arşiv doğrulaması henüz tamamlanmadı."}</p>{!local&&<><h2>Günlük veri kaynakları</h2><p>PostgreSQL: {s.sql_coverage?.status==="AVAILABLE"? "Salt okunur bağlantı etkin ("+s.sql_coverage.active_matches+" aktif maç)" : "SQL kapsamı yok veya erişilemiyor"}</p>{s.bulletin_issues?.map((issue,i)=><p key={i}>{leagueName(issue.league_id)} · {bulletinIssues[issue.reason]??"Kaynak doğrulaması tamamlanmadı"}</p>)}<h2>Avrupa kupaları ve lig gücü</h2>{Object.entries(s.europe?.league_strength??{}).map(([id,item])=><p key={id}>{leagueName(id)} · {tr(item.matches)} kupa maçı · {item.coefficient===null?"Yetersiz veri":tr(item.coefficient)+" Elo katsayısı"}</p>)}{s.europe?.edges.map(e=><p key={e.leagues.join("/")}>{e.leagues.map(leagueName).join(" / ")} · {e.matches} maç · {e.eligible?"Bağlantı eşiği geçti":"Yetersiz"}</p>)}</>}{s.blockers?.map(b=><p key={b} className={css.hash}>{b}</p>)}{local&&<h2>Geçmiş testleri</h2>}{Object.values(s.backtest??{}).map(b=><p key={b.mode}>{b.mode==="AS_OF_EVIDENCE"?"Katı zaman kanıtı":"Kronolojik deneysel"}: {tr(b.evaluated)} maç · Log Loss {b.log_loss?.toFixed(3)??"—"} · Brier {b.brier?.toFixed(3)??"—"}</p>)}</section></>}
 </>}
 </div>;
}
