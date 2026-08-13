import sportcenterLogo from '../assets/sportcenter-logo.svg'
import Icon from './ui/Icon'
import Input from './ui/Input'

export default function Header() {
  return (
    <div className="flex h-17 shrink-0 items-center justify-between gap-6 border-b border-border bg-surface-raised px-6">
      <div className="flex min-w-65 items-center gap-3">
        <img src={sportcenterLogo} alt="מרכז ספורט מודיעין" className="h-9 w-9 shrink-0" />
        <div>
          <div className="text-base font-extrabold leading-tight">מרכז ספורט מודיעין</div>
          <div className="text-xs leading-tight text-ink-subtle">מערכת ניהול · L3</div>
        </div>
      </div>

      <div className="max-w-110 flex-1">
        <Input icon="search" placeholder="חיפוש בפניה, לקוח, מדיניות..." />
      </div>

      {/* Was an empty bordered <div> with a dot — a bell-shaped hole with no
          icon and no handler. Now a real icon button; still inert until
          there's a notifications surface to open, so it's marked disabled
          rather than pretending to be clickable. */}
      <div className="flex min-w-55 items-center justify-end gap-4">
        <button
          type="button"
          disabled
          title="התראות — בקרוב"
          aria-label="התראות"
          className="relative flex h-9.5 w-9.5 items-center justify-center rounded-lg border border-border bg-surface-raised text-ink-subtle disabled:cursor-not-allowed disabled:opacity-60"
        >
          <Icon name="bell" className="h-4.5 w-4.5" />
          <span className="absolute end-2 top-2 h-1.5 w-1.5 rounded-full bg-primary" />
        </button>
      </div>
    </div>
  )
}
