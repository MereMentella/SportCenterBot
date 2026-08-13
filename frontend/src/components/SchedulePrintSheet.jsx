import { createPortal } from 'react-dom'
import { resolveDay, entriesText, weekBlocksUTC, isoOfUTC } from '../scheduleUtils'

const HEBREW_WEEKDAYS = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת'] // getUTCDay() order, Sun=0

// One row per category, matching the real printed monthly-hours sheet this
// replaces — five color-coded bands: pool hours, gym hours, אירועים,
// רחצה נפרדת, הודעות. Deliberately simplified vs. that sheet's exact
// hand-written phrasing (see schedule_render.py's module docstring for why)
// but carries the same facts, better organized: one compact title instead
// of repeating the range on every block, consistent padding, tabular time.
const ROWS = [
  { key: 'pool', label: 'שעות פעילות בריכה', bg: 'var(--color-print-pool-bg)', border: 'var(--color-print-pool-border)' },
  { key: 'gym', label: 'שעות פעילות חדר כושר', bg: 'var(--color-print-pool-bg)', border: 'var(--color-print-pool-border)' },
  { key: 'events', label: 'אירועים', bg: 'var(--color-print-events-bg)', border: 'var(--color-print-events-border)' },
  { key: 'separate', label: 'רחצה נפרדת', bg: 'var(--color-print-separate-bg)', border: 'var(--color-print-separate-border)' },
  { key: 'announcements', label: 'הודעות', bg: 'var(--color-print-announcements-bg)', border: 'var(--color-print-announcements-border)' },
]

function DayHeaderCell({ date }) {
  if (!date) return <div className="border-r border-print-border bg-print-closed-bg" />
  const day = HEBREW_WEEKDAYS[date.getUTCDay()]
  return (
    <div className="border-r border-print-border bg-print-ink px-1 py-1.5 text-center text-2xs font-bold text-white">
      {day} {date.getUTCDate()}.{date.getUTCMonth() + 1}.{date.getUTCFullYear()}
    </div>
  )
}

function RowCell({ date, weeklyDefaults, exceptions, rowKey }) {
  if (!date) return <div className="border-r border-print-border" />
  const weekday = String(date.getUTCDay() === 0 ? 6 : date.getUTCDay() - 1) // Sun=0 -> Python Mon=0..Sun=6
  const weekdayDefault = weeklyDefaults[weekday] || {}
  const exception = exceptions[isoOfUTC(date)]
  const resolved = resolveDay(weekdayDefault, exception)

  let content = ''
  if (resolved.closed) {
    content = rowKey === 'announcements' ? entriesText(resolved.announcements) || 'המרכז סגור' : rowKey === 'pool' ? 'סגור' : ''
  } else if (rowKey === 'pool') {
    content = resolved.pool
  } else if (rowKey === 'gym') {
    content = resolved.gym
  } else if (rowKey === 'separate') {
    content = resolved.separate.length > 0 ? entriesText(resolved.separate) : resolved.separateExplicit ? 'אין רחצה נפרדת' : ''
  } else {
    content = entriesText(resolved[rowKey])
  }

  return (
    <div className="border-r border-print-border px-1 py-1 text-center text-2xs leading-tight text-print-ink" style={{ fontVariantNumeric: 'tabular-nums' }}>
      {content || '—'}
    </div>
  )
}

function WeekBlock({ week, weeklyDefaults, exceptions }) {
  return (
    <div className="week-block mb-3 overflow-hidden rounded-md border border-print-border" style={{ breakInside: 'avoid' }}>
      <div className="grid" style={{ gridTemplateColumns: '110px repeat(7, 1fr)' }}>
        <div className="border-r border-print-border bg-print-ink" />
        {week.map((d, i) => <DayHeaderCell key={i} date={d} />)}
      </div>
      {ROWS.map((row) => (
        <div key={row.key} className="grid" style={{ gridTemplateColumns: '110px repeat(7, 1fr)' }}>
          <div
            className="border-r border-t border-print-border px-2 py-1 text-2xs font-bold text-print-ink"
            style={{ background: row.bg }}
          >
            {row.label}
          </div>
          {week.map((d, i) => (
            <div key={i} className="border-t border-print-border" style={{ background: d ? row.bg : 'var(--color-print-closed-bg)' }}>
              <RowCell date={d} weeklyDefaults={weeklyDefaults} exceptions={exceptions} rowKey={row.key} />
            </div>
          ))}
        </div>
      ))}
    </div>
  )
}

export default function SchedulePrintSheet({ schedule, onClose }) {
  const blocks = weekBlocksUTC(schedule.start_date, schedule.end_date)
  const monthLabel = schedule.hebrew_month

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
        <div className="text-lg font-extrabold text-ink">תצוגה להדפסה — {monthLabel} {schedule.year}</div>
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
          לוח פעילות — {monthLabel} {schedule.year}
        </h1>
        {blocks.map((week, i) => (
          <WeekBlock key={i} week={week} weeklyDefaults={schedule.weekly_defaults} exceptions={schedule.exceptions} />
        ))}
      </div>
    </div>,
    document.body
  )
}
