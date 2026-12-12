import { TopBar } from './top-bar'

export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <TopBar />
      <main className="mx-auto min-w-0 w-full max-w-[1440px] flex-1 px-4 py-5 md:px-6 lg:px-8 lg:py-6">{children}</main>
      <footer className="border-t px-4 py-4 text-xs text-muted-foreground md:px-6 lg:px-8">
        <div className="mx-auto flex max-w-[1440px] flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
          <span>MAÇ ANALİSTİ · Futbol veri ve analiz platformu</span>
          <span><a href="/hakkinda">Hakkında</a> · Model çıktıları istatistiksel değerlendirmedir, kesinlik içermez.</span>
        </div>
      </footer>
    </div>
  )
}
