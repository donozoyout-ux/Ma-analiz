'use client'

import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { motion } from 'motion/react'
import { NAV_ITEMS, isActive } from '@/lib/nav'
import { cn } from '@/lib/utils'

export function TopNav() {
  const pathname = usePathname()

  return (
    <nav aria-label="Ana navigasyon" className="border-t border-border/60">
      <ul className="no-scrollbar mx-auto flex max-w-[1440px] gap-1 overflow-x-auto px-2 md:px-4 lg:px-6">
        {NAV_ITEMS.map((item) => {
          const active = isActive(pathname, item.href)
          const Icon = item.icon
          return (
            <li key={item.href} className="relative shrink-0">
              <Link
                href={item.href}
                aria-current={active ? 'page' : undefined}
                className={cn(
                  'group relative flex h-11 items-center gap-2 rounded-md px-3 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                  active ? 'text-foreground' : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {active && (
                  <motion.span
                    layoutId="nav-pill"
                    aria-hidden="true"
                    className="absolute inset-x-0 inset-y-1.5 -z-10 rounded-md bg-accent"
                    transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                  />
                )}
                <Icon
                  aria-hidden="true"
                  className={cn(
                    'size-4 transition-transform duration-200 group-hover:-translate-y-px',
                    active ? 'text-primary' : 'text-muted-foreground group-hover:text-foreground',
                  )}
                />
                <span className="md:hidden">{item.short}</span>
                <span className="hidden md:inline">{item.label}</span>
              </Link>
              {active && (
                <motion.span
                  layoutId="nav-underline"
                  aria-hidden="true"
                  className="absolute inset-x-3 -bottom-px h-0.5 rounded-full bg-primary"
                  transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                />
              )}
            </li>
          )
        })}
      </ul>
    </nav>
  )
}
