'use client'
import dynamic from 'next/dynamic'
import { usePathname } from 'next/navigation'
import { NAV_ITEMS } from '@/lib/nav'
import { ThemeProvider } from './theme-toggle'
import { AppShell } from './app-shell'
import Template from './template'

const Legacy = dynamic(() => import('@/app/legacy'))

export function Surface({ children }: { children: React.ReactNode }) {
  const path = usePathname()
  const platform = NAV_ITEMS.some((item) => item.href === path)
  if (!platform && path !== '/' && path !== '/oran-analizi' && path !== '/oran-analizi/maclar') return <Legacy>{children}</Legacy>
  return (
    <ThemeProvider>
      {platform ? (
        <AppShell>
          <Template key={path}>{children}</Template>
        </AppShell>
      ) : (
        children
      )}
    </ThemeProvider>
  )
}
