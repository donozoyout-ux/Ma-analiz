"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { Activity, Archive, BarChart3, BrainCircuit, ChartNoAxesCombined, LayoutDashboard, Menu, Settings2, X } from "lucide-react";
import { activeSection } from "@/lib/navigation";

const links = [
 {href:"/",label:"Genel Bakış",Icon:LayoutDashboard},
 {href:"/matches",label:"Maç Merkezi",Icon:Activity},
 {href:"/predictions",label:"AI Tahminleri",Icon:BrainCircuit},
 {href:"/analysis",label:"İstatistik & Analiz",Icon:BarChart3},
 {href:"/archive",label:"Veri Arşivi",Icon:Archive},
] as const;

const primaryV6 = new Set(["/", "/v6-preview", "/matches", "/predictions", "/analysis", "/archive", "/management"]);
export function TopNavigation({v6Enabled = false}: {v6Enabled?: boolean} = {}) {
 const pathname=usePathname();
 const [open,setOpen]=useState(false);
 useEffect(()=>setOpen(false),[pathname]);
 if(pathname.startsWith("/stitch-preview") || (v6Enabled && primaryV6.has(pathname))) return null;
 const displayLabel=(label:string)=>v6Enabled ? (label==="AI Tahminleri"?"Maç Analisti":label==="İstatistik & Analiz"?"Model ve Öğrenme":label) : label;
 const active=activeSection(pathname);
 return <header className="navy-top-bar">
   <div className="navy-top-inner">
    <Link href="/" className="navy-top-brand" aria-label={v6Enabled?"MAÇ ANALİSTİ Genel Bakış":"MA-ANALİZ Genel Bakış"}>
     <span className="navy-logo"><ChartNoAxesCombined size={23} aria-hidden="true"/></span>
     <span>{v6Enabled?"MAÇ ":"MA-"}<strong>{v6Enabled?"ANALİSTİ":"ANALİZ"}</strong><small>Futbol Veri Platformu</small></span>
    </Link>
    <nav className="navy-desktop-links" aria-label="Ana menü">
      {links.map(({href,label,Icon})=><Link key={href} href={href} className={active===href?"is-active":undefined}
        aria-current={active===href?"page":undefined}><Icon size={16} aria-hidden="true"/>{displayLabel(label)}</Link>)}
    </nav>
    <div className="navy-top-actions">
      <Link href="/management" className="navy-system-link" aria-current={active==="/management"?"page":undefined}><Settings2 size={16} aria-hidden="true"/> Sistem</Link>
      <button className="navy-mobile-toggle" type="button" aria-label={open?"Menüyü kapat":"Menüyü aç"}
       aria-expanded={open} aria-controls="navy-mobile-menu" onClick={()=>setOpen(v=>!v)}>
       {open?<X size={22} aria-hidden="true"/>:<Menu size={22} aria-hidden="true"/>}
      </button>
    </div>
   </div>
   {open && <nav id="navy-mobile-menu" className="navy-mobile-links" aria-label="Mobil ana menü" onKeyDown={e=>{if(e.key==="Escape")setOpen(false)}}>
     {links.map(({href,label,Icon})=><Link key={href} href={href} onClick={()=>setOpen(false)}
      aria-current={active===href?"page":undefined} className={active===href?"is-active":undefined}><Icon size={18} aria-hidden="true"/>{displayLabel(label)}</Link>)}
     <Link href="/management" onClick={()=>setOpen(false)}><Settings2 size={18} aria-hidden="true"/>Sistem ve Ayarlar</Link>
   </nav>}
   <nav className="stitch-bottom-links" aria-label="Hızlı mobil menü">
    {links.slice(0,4).map(({href,label,Icon},index)=><Link key={href} href={href} aria-label={displayLabel(label)}
      aria-current={active===href?"page":undefined}><Icon size={20} aria-hidden="true"/>
      <span>{(v6Enabled?["Genel Bakış","Maçlar","Maç Analisti","Öğrenme"]:["Genel Bakış","Maçlar","Tahminler","Analiz"])[index]}</span></Link>)}
   </nav>
 </header>;
}
