import type { Metadata } from "next";
import localFont from "next/font/local";
import "./globals.css";
import "../styles/design-tokens.css";
import "./motion.css";
import "./premium-dashboard.css";
import "./stitch-live.css";
import "./stitch-home.css";
import "./stitch-bulletin.css";
import "./navy-premium.css";
import "./navy-match-center.css";
import "./navy-phase3.css";
import "./stitch-production.css";
import { TopNavigation } from "@/components/top-navigation";
import { ApplicationSurface } from "@/components/application-surface";
import { AppFooter } from "@/components/app-footer";
import { v6ReadOnlyRelease } from "@/lib/v6-release";
const inter = localFont({src:"./fonts/inter.ttf",variable:"--font-inter",weight:"100 900",display:"swap"});
const space = localFont({src:"./fonts/spacegrotesk.ttf",variable:"--font-space",weight:"300 700",display:"swap"});
const bebas = localFont({src:"./fonts/bebasneue.ttf",variable:"--font-bebas",weight:"400",display:"swap",preload:false});
const outfit = localFont({src:"./fonts/outfit.ttf",variable:"--font-outfit",weight:"100 900",display:"swap"});
const geist = localFont({src:"./fonts/geist.ttf",variable:"--font-geist",weight:"100 900",display:"swap"});
const geistMono = localFont({src:"./fonts/geistmono.ttf",variable:"--font-geist-mono",weight:"100 900",display:"swap"});

export const metadata: Metadata = { title: "MAÇ ANALİSTİ | Futbol Veri ve Analiz", description: "Gerçek maç verileri, oran hareketleri ve kanıta dayalı analiz paneli." };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  const v6Enabled = v6ReadOnlyRelease();
  return <html lang="tr" className={`${inter.variable} ${space.variable} ${bebas.variable} ${outfit.variable} ${geist.variable} ${geistMono.variable}`}><body><a className="skip-link" href="#main-content">İçeriğe geç</a><ApplicationSurface><TopNavigation v6Enabled={v6Enabled}/><main id="main-content" className="main">{children}</main><AppFooter v6Enabled={v6Enabled}/></ApplicationSurface></body></html>;
}
