// Shared inline approve/reject affordance for an agent proposal, rendered at
// the exact spot the change would land (a KB item, a notice card, a
// complaint row, a schedule day). Violet is used nowhere else in this app's
// palette (primary #21C2F8, success #27AE60, danger #C6431E, borders
// #DFEBFA) — reserved so "this is a proposal, not yet real" reads at a
// glance and never collides with the existing open/handled status pills.
export const SUGGESTION_COLOR = '#7C5CFC'
export const SUGGESTION_BG = '#F3F0FF'
export const SUGGESTION_BORDER = '#C9BBFF'

export function SuggestionDiff({ before, after }) {
  return (
    <span className="leading-relaxed">
      <span className="text-[#8FB7D6] line-through decoration-2">{before}</span>{' '}
      <span className="font-bold" style={{ color: SUGGESTION_COLOR }}>{after}</span>
    </span>
  )
}

export default function SuggestionControls({ warnings, destructive, status, error, onApprove, onReject }) {
  if (status === 'error') {
    return <div className="mt-2 text-[11.5px] font-bold text-[#C6431E]">שגיאה: {error}</div>
  }
  if (status === 'applied') {
    return <div className="mt-2 text-[11.5px] font-bold text-[#1f8a44]">✓ עודכן</div>
  }

  const busy = status === 'applying'
  return (
    <div className="mt-2 flex flex-col gap-1.5">
      {warnings?.length > 0 && (
        <div className="flex flex-col gap-0.5">
          {warnings.map((w, i) => (
            <div key={i} className="text-[11.5px] font-semibold text-[#8a5b1f]">⚠ {w}</div>
          ))}
        </div>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={onApprove}
          className={`rounded-lg px-3.5 py-1.5 text-[12px] font-bold text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-50 ${
            destructive ? 'bg-[#C6431E] hover:bg-[#a8371a] focus-visible:outline-[#C6431E]' : 'hover:opacity-90 focus-visible:outline-[#7C5CFC]'
          }`}
          style={destructive ? undefined : { background: SUGGESTION_COLOR }}
        >
          {busy ? 'מעדכן…' : destructive ? 'אישור מחיקה' : 'אישור'}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onReject}
          className="rounded-lg border border-[#DFEBFA] bg-white px-3.5 py-1.5 text-[12px] font-bold text-[#5b7b8f] hover:bg-[#F5FAFE] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#8FB7D6] disabled:opacity-50"
        >
          ביטול
        </button>
      </div>
    </div>
  )
}
