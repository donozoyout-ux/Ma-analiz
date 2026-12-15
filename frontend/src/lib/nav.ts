import {
  Activity,
  Archive,
  BrainCircuit,
  CalendarDays,
  LayoutGrid,
  LineChart,
  ServerCog,
  Ticket,
  type LucideIcon,
} from 'lucide-react'

export type NavItem = {
  href: string
  label: string
  short: string
  icon: LucideIcon
}

export function isActive(pathname: string, href: string) {
  return href === '/' ? pathname === '/' : pathname.startsWith(href)
}

export const NAV_ITEMS: NavItem[] = [
  { href: '/genel-bakis', label: 'Genel Bakış', short: 'Genel', icon: LayoutGrid },
  { href: '/mac-merkezi', label: 'Maç Merkezi', short: 'Maçlar', icon: CalendarDays },
  { href: '/mac-analisti', label: 'Maç Analisti', short: 'Analist', icon: Activity },
  { href: '/model', label: 'Model ve Öğrenme', short: 'Model', icon: BrainCircuit },
  { href: '/performans', label: 'Tahmin Performansı', short: 'Performans', icon: LineChart },
  { href: '/kupon-simulasyonu', label: 'Kupon Simülasyonu', short: 'Kupon', icon: Ticket },
  { href: '/arsiv', label: 'Veri Arşivi', short: 'Arşiv', icon: Archive },
  { href: '/sistem', label: 'Sistem', short: 'Sistem', icon: ServerCog },
]
