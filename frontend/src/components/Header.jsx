import sportcenterLogo from '../assets/sportcenter-logo.svg'
import Icon from './ui/Icon'

export default function Header() {
  return (
    <div className="flex h-17 shrink-0 items-center justify-between gap-6 border-b border-border bg-surface-raised px-6">
      <div className="flex items-center gap-3">
        <img src={sportcenterLogo} alt="מרכז ספורט מודיעין" className="h-9 w-9 shrink-0" />
        <div className="text-base font-extrabold leading-tight">מרכז ספורט מודיעין</div>
      </div>

      {/* Real icon button, marked disabled rather than pretending to be
          clickable — inert until there's a notifications surface to open.
          No unread-dot: that implied a pending message that doesn't exist. */}
      <button
        type="button"
        disabled
        title="התראות — בקרוב"
        aria-label="התראות"
        className="flex h-9.5 w-9.5 items-center justify-center rounded-lg border border-border bg-surface-raised text-ink-subtle disabled:cursor-not-allowed disabled:opacity-60"
      >
        <Icon name="bell" className="h-4.5 w-4.5" />
      </button>
    </div>
  )
}
