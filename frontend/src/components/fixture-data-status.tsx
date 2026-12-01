"use client";

import { useEffect, useState } from "react";
import { formatMatchTime } from "@/lib/matches";

type Run={at:string;url:string;conclusion:string};
type Status={start:string;end:string;leagues:{
  league_id:string;league:string;source:string;status:string;fixtures:number|null;verified_days:number}[];
  workflow:{status:string;last_success:Run|null;last_error:Run|null;verification:{status:string;
    range:null;verified_fixtures:number|null;source_blocks:null;r2_verification:string|null}}};
const label:Record<string,string>={DOĞRULANDI:"Doğrulandı",VERİ_YOK:"Veri yok",KAYNAK_ENGELLİ:"Kaynak engelli",
  R2_OKUMA_HATASI:"R2 okuma hatası"};

function RunLink({run}:{run:Run|null}) {
  return run?<a className="text-link" href={run.url} target="_blank" rel="noreferrer">{formatMatchTime(run.at)}</a>:<>Görünen kayıt yok</>;
}

export function FixtureDataStatus() {
  const [status,setStatus]=useState<Status>();
  const [failed,setFailed]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    fetch("/api/v1/archive/r2/fixture-status",{signal:controller.signal,cache:"no-store"})
      .then(async response=>{
        if(!response.ok)throw new Error();
        const value=await response.json() as Status;
        if(!Array.isArray(value.leagues)||!value.workflow)throw new Error();
        if(!controller.signal.aborted)setStatus(value);
      })
      .catch(()=>{if(!controller.signal.aborted)setFailed(true);});
    return ()=>controller.abort();
  },[]);
  return <section className="card match-list-panel" aria-labelledby="fixture-data-heading">
    <h2 id="fixture-data-heading" className="section-title">Fikstür Veri Durumu</h2>
    {failed?<p role="alert">Kaynak verisi geçici olarak okunamadı.</p>:!status?<p role="status">R2 fikstür penceresi okunuyor…</p>:<>
      <p className="scope-note">Türkiye saati · {status.start} – {status.end}</p>
      <div className="records-scroll" tabIndex={0} role="region" aria-label="Lig fikstür durumları">
        <table className="records-table"><thead><tr><th scope="col">Lig</th><th scope="col">Gelecek 14 gün</th>
          <th scope="col">R2 durumu</th><th scope="col">Kaynak</th></tr></thead><tbody>
          {status.leagues.map(row=><tr key={row.league_id}><th scope="row">{row.league}</th>
            <td>{row.fixtures===null?"—":`${row.fixtures} maç${row.status==="R2_OKUMA_HATASI"?" (kısmi)":""}`}</td>
            <td>{label[row.status]??row.status}{row.verified_days>0&&` · ${row.verified_days} kayıtlı gün`}</td>
            <td>{row.source}</td></tr>)}
        </tbody></table>
      </div>
      <h3 className="section-title">Günlük R2 kontrolü</h3>
      {status.workflow.status==="NOT_CONFIGURED"?<p>GitHub Actions çalışma bilgisi alınamadı · NOT_CONFIGURED</p>:<>
        <p>Son başarılı çalışma · <RunLink run={status.workflow.last_success}/></p>
        <p>Son hatalı çalışma · <RunLink run={status.workflow.last_error}/></p>
      </>}
      <p>Çalıştırmanın tarih aralığı, doğrulanan fikstür sayısı, kaynak engelleri ve R2 sonucu · {status.workflow.verification.status}</p>
      <p className="scope-note">Üstteki tablo mevcut arşivi okur. GitHub çalıştırmasının özet verileri ayrı kaynaktır.</p>
    </>}
  </section>;
}
