'use client'
import './globals.css'
import '../styles/design-tokens.css'
import './motion.css'
import './premium-dashboard.css'
import './stitch-live.css'
import './stitch-home.css'
import './stitch-bulletin.css'
import './navy-premium.css'
import './navy-match-center.css'
import './navy-phase3.css'
import './stitch-production.css'
import { TopNavigation } from '@/components/top-navigation'
import { ApplicationSurface } from '@/components/application-surface'
import { AppFooter } from '@/components/app-footer'
export default function Legacy({ children }: { children: React.ReactNode }) {
  return (
    <ApplicationSurface>
      <TopNavigation />
      <main id="main-content" className="main">
        {children}
      </main>
      <AppFooter />
    </ApplicationSurface>
  )
}
