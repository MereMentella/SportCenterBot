// Was defined locally inside Shifts.jsx and used exactly once, while
// Complaints.jsx used a raw unstyled <input type="checkbox"> for the same
// "toggle a filter" job — two visual languages for one boolean.
//
// The thumb overshoots slightly on the way across (a spring-ish cubic-bezier
// with a >1 output) rather than moving linearly — the kind of detail that
// separates a real control from a styled div.

export default function Switch({ checked, onChange, label, tone = 'primary', disabled = false }) {
  const onColor = tone === 'danger' ? 'var(--color-danger)' : 'var(--color-primary)'

  return (
    <label
      className={`flex items-center gap-2.5 text-sm text-ink ${
        disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer'
      }`}
    >
      <span
        role="switch"
        aria-checked={checked}
        aria-disabled={disabled || undefined}
        tabIndex={disabled ? -1 : 0}
        onClick={() => !disabled && onChange(!checked)}
        onKeyDown={(e) =>
          !disabled &&
          (e.key === 'Enter' || e.key === ' ') &&
          (e.preventDefault(), onChange(!checked))
        }
        className="relative inline-flex h-5.5 w-9.5 shrink-0 items-center rounded-full transition-colors duration-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        style={{ background: checked ? onColor : 'var(--color-border)' }}
      >
        <span
          className="inline-block h-4 w-4 rounded-full bg-white shadow-sm"
          style={{
            transform: checked ? 'translateX(-18px)' : 'translateX(-2px)',
            transition: 'transform 260ms cubic-bezier(0.34, 1.56, 0.64, 1)',
          }}
        />
      </span>
      {label}
    </label>
  )
}
