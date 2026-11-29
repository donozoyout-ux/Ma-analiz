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
import { TopNavigation } from "@/components/top-navigation";
import { ApplicationSurface } from "@/components/application-surface";
import { AppFooter } from "@/components/app-footer";
const inter = localFont({src:"./fonts/inter.ttf",variable:"--font-inter",weight:"100 900",display:"swap"});
const space = localFont({src:"./fonts/spacegrotesk.ttf",variable:"--font-space",weight:"300 700",display:"swap"});
const bebas = localFont({src:"./fonts/bebasneue.ttf",variable:"--font-bebas",weight:"400",display:"swap",preload:false});

export const metadata: Metadata = { title: "Maçanaliz | Futbol Veri ve Analiz", description: "Gerçek maç verileri, oran hareketleri ve kanıta dayalı analiz paneli." };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="tr" className={`${inter.variable} ${space.variable} ${bebas.variable}`}><body><a className="skip-link" href="#main-content">İçeriğe geç</a><ApplicationSurface><TopNavigation/><main id="main-content" className="main">{children}</main><AppFooter/></ApplicationSurface></body></html>;
}
