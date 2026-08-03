import { useRole } from '../RoleContext'

const dots = ['var(--color-accent-red)', 'var(--color-accent-orange)', 'var(--color-accent-yellow)', 'var(--color-success)']

export default function Header() {
  const { roleInfo, toggleRole } = useRole()

  return (
    <div className="flex h-17 shrink-0 items-center justify-between gap-6 border-b border-border px-6">
      <div className="flex min-w-65 items-center gap-3">
        <div className="flex gap-1">
          {dots.map((c) => (
            <div key={c} className="h-2 w-2 rounded-sm" style={{ background: c }} />
          ))}
        </div>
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
        <button
          onClick={toggleRole}
          title="החלף תפקיד (הדגמה בלבד, ללא התחברות אמיתית)"
          className="rounded-lg border border-border bg-surface px-3 py-1.5 text-2xs font-bold text-ink-muted hover:bg-border"
        >
          תפקיד: {roleInfo.label} ⇄
        </button>
        <div className="relative h-9 w-9 rounded-[10px] border border-border bg-surface-raised hover:bg-border">
          <div className="absolute left-2.25 top-2 h-1.25 w-1.25 rounded-full bg-primary" />
        </div>
        <div className="flex items-center gap-2.5">
          <div className="text-right">
            <div className="text-sm font-bold">{roleInfo.name}</div>
            <div className="text-2xs text-ink-muted">{roleInfo.label}</div>
          </div>
          <div className="flex h-9 w-9 items-center justify-center rounded-full bg-border text-sm font-bold">
            {roleInfo.initials}
          </div>
        </div>
      </div>
    </div>
  )
}
