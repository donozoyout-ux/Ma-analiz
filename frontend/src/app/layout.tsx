import { Geist, Geist_Mono } from 'next/font/google'
const GeistSans = Geist({ subsets: ['latin', 'latin-ext'], variable: '--font-geist' })
const GeistMono = Geist_Mono({ subsets: ['latin', 'latin-ext'], variable: '--font-geist-mono' })
import { Surface } from '@/components/shell/surface'
import './globals-v0.css'

export const metadata = { title: 'MAÇ ANALİSTİ — Futbol veri ve analiz platformu' }

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html
      lang="tr"
      className={`${GeistSans.variable} ${GeistMono.variable} bg-background`}
      suppressHydrationWarning
    >
      <body className="antialiased">
        <Surface>{children}</Surface>
      </body>
    </html>
  )
}
