"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { LayoutDashboard, Activity, BrainCircuit, BarChart3 } from "lucide-react";
const items = [
 {href:"/",label:"Genel Bakış",Icon:LayoutDashboard},
 {href:"/matches",label:"Maçlar",Icon:Activity},
 {href:"/predictions",label:"Tahminler",Icon:BrainCircuit},
 {href:"/analysis",label:"Analiz",Icon:BarChart3}
] as const;
export function StitchMobileNavigation() {
 const pathname=usePathname();
 if(pathname.startsWith("/stitch-preview")) return null;
 return <nav className="stitch-live-bottom-nav" aria-label="Mobil ana menü">
  {items.map(({href,label,Icon}) => {
   const current=href==="/" ? pathname==="/" : pathname===href || pathname.startsWith(href+"/");
   return <Link key={href} href={href} aria-current={current?"page":undefined} className={current?"is-active":undefined}><Icon size={20} aria-hidden="true"/><span>{label}</span></Link>;
  })}
 </nav>;
}
