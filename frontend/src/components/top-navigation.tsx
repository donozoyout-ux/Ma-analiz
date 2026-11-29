"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Menu, X } from "lucide-react";
import { usePathname } from "next/navigation";
import { sections, activeSection } from "@/lib/navigation";
import { useReducedMotion } from "@/lib/reduced-motion";

const navLinks = [
  { title: "Genel Bakış", href: "/", Icon: "LayoutDashboard" },
  { title: "Maç Merkezi", href: "/matches", Icon: "Activity" },
  { title: "AI Tahminleri", href: "/predictions", Icon: "BrainCircuit" },
  { title: "İstatistik & Analiz", href: "/analysis", Icon: "BarChart3" },
  { title: "Veri Arşivi", href: "/archive", Icon: "Boxes" },
];

export function TopNavigation() {
  const pathname = usePathname();
  const active = activeSection(pathname);
  const [mobileOpen, setMobileOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  const linksContainer = useRef<HTMLDivElement>(null);
  const [reduced, setReduced] = useState(false);

  useEffect(() => {
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    setReduced(prefersReduced.matches);
    const listener = () => setReduced(prefersReduced.matches);
    prefersReduced.addEventListener("change", listener);
    return () => prefersReduced.removeEventListener("change", listener);
  }, []);

  const handleMobileMenu = () => setMobileOpen(!mobileOpen);

  return (
    <nav className="top-navigation bg-secondary/80 backdrop-blur-md border-b border-border/60 shadow-sm">
      <div className="max-w-7xl mx-auto px-6 py-3 flex items-center justify-between">
        {/* Left: Brand */}
        <div className="flex items-center gap-3">
          <Link href="/" className="flex items-center gap-2">
            <span className="material-symbols-outlined text-2xl" aria-hidden="true">query_stats</span>
            <span className="font-bold text-lg tracking-tighter">MA-ANALİZ</span>
            <small className="text-text-secondary-opacity">Futbol Veri Platformu</small>
          </Link>
        </div>

        {/* Center: Navigation */}
        <div className="hidden lg:flex items-center gap-8">
          {navLinks.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              className={`nav-link${active === link.href ? " active" : ""} transition-colors duration-200`}
              aria-current={active === link.href ? "page" : undefined}
            >
              <span className="material-symbols-outlined text-sm" aria-hidden="true">{link.Icon}</span>
              <span className="text-sm font-medium text-text-primary">{link.title}</span>
            </Link>
          ))}
        </div>

        {/* Right: Mobile menu */}
        <div className="flex items-center gap-3">
          <button
            aria-label="Menü"
            onClick={handleMobileMenu}
            className="p-2 rounded-lg hover:bg-primary/10 transition-colors"
            aria-expanded={mobileOpen}
          >
            <Menu size={24} />
          </button>

          {mobileOpen && (
            <div className="fixed top-full left-0 right-0 bg-primary/90 backdrop-blur-md border-t border-border/60 p-6 flex flex-col gap-4">
              {navLinks.map((link) => (
                <Link
                  key={link.href}
                  href={link.href}
                  className="flex items-center gap-3 text-text-primary hover:text-accent-blue transition-colors"
                >
                  <span className="material-symbols-outlined text-lg" aria-hidden="true">{link.Icon}</span>
                  <span>{link.title}</span>
                </Link>
              ))}
              <button onClick={handleMobileMenu} className="mt-auto justify-self-end">
                <X size={24} />
              </button>
            </div>
          )}
        </div>
      </div>
    </nav>
  );
}