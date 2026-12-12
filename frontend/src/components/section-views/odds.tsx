"use client"
import { useEffect, useState } from "react"
import { MatchExplorer } from "@/components/match-explorer";
export default function Page() {
  const [provider,setProvider] = useState("UNKNOWN")
  useEffect(()=>{
    const controller = new AbortController()
    fetch("/api/v1/health",{signal:controller.signal})
      .then(r=>r.ok?r.json():null)
      .then(body=>setProvider(body?.services?.odds==="NOT_CONFIGURED"?"NOT_CONFIGURED":"UNKNOWN"))
      .catch(()=>{})
    return ()=>controller.abort()
  },[])
  return <><header className="topbar"><div><div className="eyebrow">MAÇ ANALİSTİ / MAÇ MERKEZİ</div><h1 className="title">Oran analizi</h1><p className="page-intro">Bir maç seçerek açılış, son kayıt ve kapanış oranlarını karşılaştırın.</p></div><span className="today-chip">Türkiye saati · UTC+3</span></header>{provider==="NOT_CONFIGURED" && <p role="status">Oran sağlayıcısı yapılandırılmadı · NOT_CONFIGURED</p>}<MatchExplorer mode="odds" /></>; }
