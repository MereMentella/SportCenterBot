import { createPortal } from 'react-dom'
import { weekDatesUTC, resolveCellText, HEBREW_WEEKDAYS_UTC } from '../rosterUtils'

// Print sheet matching the real hand-written weekly roster (משמרות קבלה):
// one row per worker, one column per day — the exact structure the manager
// already sends, just generated instead of typed. Modeled directly on
// SchedulePrintSheet.jsx (same print-root/@media print approach, same
// print-only token family) — see that file for why this is a separate,
// intentionally simplified renderer rather than shared markup.

function HeaderCell({ date }) {
  return (
    <div className="border-r border-print-border bg-print-ink px-1 py-1.5 text-center text-2xs font-bold text-white">
      {HEBREW_WEEKDAYS_UTC[date.getUTCDay()]}
      <div className="tabular-nums">{date.getUTCDate()}.{date.getUTCMonth() + 1}.{date.getUTCFullYear()}</div>
    </div>
  )
}

function Row({ worker, dates, assignments, shiftSlots }) {
  return (
    <div className="grid" style={{ gridTemplateColumns: '110px repeat(7, 1fr)' }}>
      <div className="border-r border-t border-print-border bg-print-pool-bg px-2 py-1 text-2xs font-bold text-print-ink">
        {worker.name}
      </div>
      {dates.map((d, i) => {
        const iso = d.toISOString().slice(0, 10)
        const text = resolveCellText(assignments[worker.id]?.[iso], shiftSlots)
        return (
          <div
            key={i}
            className="border-r border-t border-print-border px-1 py-1 text-center text-2xs leading-tight text-print-ink"
            style={{ fontVariantNumeric: 'tabular-nums' }}
          >
            {text || '—'}
          </div>
        )
      })}
    </div>
  )
}

export default function RosterPrintSheet({ roster, sunday, week, onClose }) {
  const dates = weekDatesUTC(sunday)
  const activeWorkers = roster.workers.filter((w) => w.active)

  return createPortal(
    <div className="print-root" dir="rtl">
      <style>{`
        .print-root {
          position: fixed;
          inset: 0;
          z-index: 9999;
          overflow-y: auto;
          background: white;
        }
        @media print {
          body > *:not(.print-root) { display: none !important; }
          .print-root { position: static; overflow: visible; }
          @page { size: A4 landscape; margin: 8mm; }
          * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
        }
      `}</style>

      <div className="no-print sticky top-0 z-10 flex items-center justify-between border-b border-border bg-white px-6 py-3 print:hidden">
        <div className="text-lg font-extrabold text-ink">תצוגה להדפסה — משמרות קבלה</div>
        <div className="flex gap-2">
          <button
            onClick={() => window.print()}
            className="rounded-lg bg-primary px-4 py-2 text-sm font-bold text-white hover:bg-primary-hover"
          >
            הדפסה
          </button>
          <button
            onClick={onClose}
            className="rounded-lg border border-border bg-white px-4 py-2 text-sm font-bold text-ink-muted hover:bg-surface"
          >
            סגור
          </button>
        </div>
      </div>

      <div className="mx-auto max-w-[1200px] p-6">
        <h1 className="mb-3 text-center text-lg font-extrabold text-print-ink">
          משמרות קבלה — {dates[0].getUTCDate()}.{dates[0].getUTCMonth() + 1}–{dates[6].getUTCDate()}.{dates[6].getUTCMonth() + 1}.{dates[6].getUTCFullYear()}
        </h1>
        <div className="overflow-hidden rounded-md border border-print-border" style={{ breakInside: 'avoid' }}>
          <div className="grid" style={{ gridTemplateColumns: '110px repeat(7, 1fr)' }}>
            <div className="border-r border-print-border bg-print-ink" />
            {dates.map((d, i) => <HeaderCell key={i} date={d} />)}
          </div>
          {activeWorkers.map((w) => (
            <Row key={w.id} worker={w} dates={dates} assignments={week.assignments} shiftSlots={roster.shift_slots} />
          ))}
        </div>
      </div>
    </div>,
    document.body
  )
}
