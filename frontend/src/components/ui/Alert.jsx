import Icon from './Icon'

// Every section handles its own error the same way — a bare <div
// className="text-sm text-danger">{message}</div>, no icon, no container,
// no dismiss. Complaints.jsx gets this first; the rest adopt it during
// their own passes rather than all at once here.
const TONES = {
  danger: { bg: 'bg-danger-bg', border: 'border-danger-border', text: 'text-danger', icon: 'warning' },
  warning: { bg: 'bg-warning-bg', border: 'border-warning-border', text: 'text-warning', icon: 'warning' },
  success: { bg: 'bg-success-bg', border: 'border-success-border', text: 'text-success', icon: 'check' },
  primary: { bg: 'bg-primary-subtle', border: 'border-primary-subtle-border', text: 'text-primary', icon: 'sparkle' },
}

export default function Alert({ tone = 'danger', children, onDismiss, className = '' }) {
  const t = TONES[tone]
  return (
    <div
      role={tone === 'danger' ? 'alert' : 'status'}
      className={`flex items-start gap-2 rounded-lg border px-3 py-2.5 text-sm ${t.bg} ${t.border} ${t.text} ${className}`}
    >
      <Icon name={t.icon} className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="סגור התראה"
          className="shrink-0 opacity-60 hover:opacity-100"
        >
          <Icon name="close" className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  )
}
