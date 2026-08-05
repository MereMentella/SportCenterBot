import sportcenterLogo from '../assets/sportcenter-logo.svg'

export default function Header() {
  return (
    <div className="flex h-17 shrink-0 items-center justify-between gap-6 border-b border-border px-6">
      <div className="flex min-w-65 items-center gap-3">
        <img src={sportcenterLogo} alt="מרכז ספורט מודיעין" className="h-9 w-9 shrink-0" />
        <div>
          <div className="text-base font-extrabold leading-tight">מרכז ספורט מודיעין</div>
          <div className="text-xs leading-tight text-ink-muted">מערכת ניהול · L3</div>
        </div>
      </div>

      <div className="max-w-110 flex-1">
        <input
          type="text"
          placeholder="חיפוש בפניה, לקוח, מדיניות..."
          className="h-9.5 w-full rounded-[10px] border border-border bg-surface-raised px-3.5 text-sm text-ink"
        />
      </div>

      <div className="flex min-w-55 items-center justify-end gap-4">
        <div className="relative h-9 w-9 rounded-[10px] border border-border bg-surface-raised hover:bg-border">
          <div className="absolute left-2.25 top-2 h-1.25 w-1.25 rounded-full bg-primary" />
        </div>
      </div>
    </div>
  )
}
