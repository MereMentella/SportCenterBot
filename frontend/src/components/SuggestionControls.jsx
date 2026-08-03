// Shared inline approve/reject affordance for an agent proposal, rendered at
// the exact spot the change would land (a KB item, a notice card, a
// complaint row, a schedule day). Violet is used nowhere else in this app's
// palette (primary, success, danger, borders — see index.css @theme)
// — reserved so "this is a proposal, not yet real" reads at a
// glance and never collides with the existing open/handled status pills.
export const SUGGESTION_COLOR = '#7C5CFC'
export const SUGGESTION_BG = '#F3F0FF'
export const SUGGESTION_BORDER = '#C9BBFF'

export function SuggestionDiff({ before, after }) {
  return (
    <span className="leading-relaxed">
      <span className="text-ink-faint line-through decoration-2">{before}</span>{' '}
      <span className="font-bold" style={{ color: SUGGESTION_COLOR }}>{after}</span>
    </span>
  )
}

export default function SuggestionControls({ warnings, destructive, status, error, onApprove, onReject }) {
  if (status === 'error') {
    return <div className="mt-2 text-2xs font-bold text-danger">שגיאה: {error}</div>
  }
  if (status === 'applied') {
    return <div className="mt-2 text-2xs font-bold text-success">✓ עודכן</div>
  }

  const busy = status === 'applying'
  return (
    <div className="mt-2 flex flex-col gap-1.5">
      {warnings?.length > 0 && (
        <div className="flex flex-col gap-0.5">
          {warnings.map((w, i) => (
            <div key={i} className="text-2xs font-semibold text-warning">⚠ {w}</div>
          ))}
        </div>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={onApprove}
          className={`rounded-lg px-3.5 py-1.5 text-xs font-bold text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-50 ${
            destructive ? 'bg-danger hover:bg-danger-hover focus-visible:outline-danger' : 'hover:opacity-90 focus-visible:outline-suggestion'
          }`}
          style={destructive ? undefined : { background: SUGGESTION_COLOR }}
        >
          {busy ? 'מעדכן…' : destructive ? 'אישור מחיקה' : 'אישור'}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onReject}
          className="rounded-lg border border-border bg-white px-3.5 py-1.5 text-xs font-bold text-ink-subtle hover:bg-surface focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink-faint disabled:opacity-50"
        >
          ביטול
        </button>
      </div>
    </div>
  )
}
