import { createPortal } from 'react-dom'
import { resolveDay, entriesText, weekBlocksUTC, isoOfUTC, effectiveWeekdayDefault } from '../scheduleUtils'
import Button from './ui/Button'

const HEBREW_WEEKDAYS = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת'] // getUTCDay() order, Sun=0

// One row per category, matching the real printed monthly-hours sheet this
// replaces: pool hours, gym hours, אירועים, רחצה נפרדת, הודעות. Black &
// white by design (2026-08-16 request) — a hard-printed copy on a cheap
// office printer shouldn't depend on color to be legible, and toner-heavy
// fills smear on repeat prints. Categories separate by the bold row-label
// column and hairline rules instead of fill color; the four --color-print-*
// bg/border tokens stay defined in index.css for RosterPrintSheet.jsx,
// which still uses them.
//
// pool/gym always render. The other three are per-week conditional (see
// weekRows below) — most weeks have no events, and a row of seven dashes
// for a category nobody used that week was most of the sheet's visual
// noise (2026-08-26 redesign).
const ROWS = [
  { key: 'pool', label: 'שעות פעילות בריכה' },
  { key: 'gym', label: 'שעות פעילות חדר כושר' },
  { key: 'events', label: 'אירועים' },
  { key: 'separate', label: 'רחצה נפרדת' },
  { key: 'announcements', label: 'הודעות' },
]
const ALWAYS_ROWS = new Set(['pool', 'gym'])

// Resolves one calendar cell down to the same shape resolveDay() already
// produces — null for an out-of-month padding slot (week[i] is null),
// computed once per day and shared by every row + the week's row-visibility
// check, instead of each row recomputing it independently.
function resolveCell(date, weeklyDefaults, exceptions, anchorIso) {
  if (!date) return null
  const weekday = String(date.getUTCDay() === 0 ? 6 : date.getUTCDay() - 1) // Sun=0 -> Python Mon=0..Sun=6
  const iso = isoOfUTC(date)
  const rawWeekdayDefault = weeklyDefaults[weekday] || {}
  const weekdayDefault = effectiveWeekdayDefault(rawWeekdayDefault, iso, anchorIso)
  return resolveDay(weekdayDefault, exceptions[iso])
}

// Whether `rowKey` has anything to show on any day of the week — decides
// whether the row is worth printing at all for that week.
function rowHasContent(rowKey, resolvedDays) {
  return resolvedDays.some((r) => {
    if (!r) return false
    // A closed day only ever contributes to the announcements row (the
    // "המרכז סגור" fallback) — pool/gym/events/separate all print blank,
    // so they can't be what makes the row worth showing.
    if (r.closed) return rowKey === 'announcements'
    if (rowKey === 'separate') return r.separate.length > 0 || r.separateExplicit
    return (r[rowKey] || []).length > 0
  })
}

// Exact same per-cell text logic the original single-day RowCell used,
// just operating on an already-resolved day instead of re-resolving it.
// Blank ('') for an optional row with nothing to say — no dash filler;
// '—' stays reserved for pool/gym, where "no hours listed" is itself
// meaningful.
function cellContent(rowKey, resolved) {
  if (!resolved) return ''
  if (resolved.closed) {
    if (rowKey === 'pool') return 'סגור'
    if (rowKey === 'announcements') return entriesText(resolved.announcements) || 'המרכז סגור'
    return ''
  }
  if (rowKey === 'pool') return resolved.pool || '—'
  if (rowKey === 'gym') return resolved.gym || '—'
  if (rowKey === 'separate') {
    return resolved.separate.length > 0 ? entriesText(resolved.separate) : resolved.separateExplicit ? 'אין רחצה נפרדת' : ''
  }
  return entriesText(resolved[rowKey])
}

// Two-line header: weekday name on top, day.month beneath — no year (it's
// already in the page title, repeating it 7x per week was pure noise).
// Blank for an out-of-month padding slot — plain white, not grey; grey is
// reserved for closed days only (see WeekBlock).
function DayHeaderCell({ date }) {
  if (!date) return <div className="border-b-2 border-s border-print-border bg-white" />
  return (
    <div className="border-b-2 border-s border-print-border bg-white px-1 py-1.5 text-center">
      <div className="text-xs font-bold text-print-ink">{HEBREW_WEEKDAYS[date.getUTCDay()]}</div>
      <div className="text-2xs tabular-nums text-print-ink/60">
        {date.getUTCDate()}.{date.getUTCMonth() + 1}
      </div>
    </div>
  )
}

function RowCell({ rowKey, resolved }) {
  const content = cellContent(rowKey, resolved)
  const emphasize = rowKey === 'pool' || rowKey === 'gym'
  return (
    <div
      className={`border-s border-print-border px-1 py-1 text-center leading-tight text-print-ink ${
        emphasize ? 'text-xs font-semibold' : 'text-2xs'
      }`}
      style={{ fontVariantNumeric: 'tabular-nums' }}
    >
      {content}
    </div>
  )
}

// D.M – D.M caption above each week block — `week` always has 7 slots but
// the first/last real week of the month clips at the actual range, so the
// caption is derived from whichever slots are non-null rather than
// week[0]/week[6] directly.
function weekCaption(week) {
  const first = week.find(Boolean)
  const last = [...week].reverse().find(Boolean)
  if (!first || !last) return ''
  const fmt = (d) => `${d.getUTCDate()}.${d.getUTCMonth() + 1}`
  return first === last ? fmt(first) : `${fmt(first)} – ${fmt(last)}`
}

function WeekBlock({ week, weeklyDefaults, exceptions, anchorIso }) {
  const resolvedDays = week.map((d) => resolveCell(d, weeklyDefaults, exceptions, anchorIso))
  const rowsToShow = ROWS.filter((row) => ALWAYS_ROWS.has(row.key) || rowHasContent(row.key, resolvedDays))

  return (
    <div className="mb-4">
      <div className="mb-1 text-2xs font-bold text-print-ink/60">{weekCaption(week)}</div>
      <div className="week-block overflow-hidden border border-print-border" style={{ breakInside: 'avoid' }}>
        <div className="grid" style={{ gridTemplateColumns: '110px repeat(7, 1fr)' }}>
          <div className="border-b-2 border-print-border bg-white" />
          {week.map((d, i) => <DayHeaderCell key={i} date={d} />)}
        </div>
        {rowsToShow.map((row) => (
          <div key={row.key} className="grid" style={{ gridTemplateColumns: '110px repeat(7, 1fr)' }}>
            <div className="border-e-2 border-t border-print-border bg-white px-2 py-1 text-2xs font-bold text-print-ink">
              {row.label}
            </div>
            {week.map((d, i) => {
              const resolved = resolvedDays[i]
              const closed = Boolean(resolved?.closed)
              return (
                <div
                  key={i}
                  className="border-t border-print-border"
                  style={{ background: closed ? 'var(--color-print-closed-bg)' : 'white' }}
                >
                  <RowCell rowKey={row.key} resolved={resolved} />
                </div>
              )
            })}
          </div>
        ))}
      </div>
    </div>
  )
}

export default function SchedulePrintSheet({ schedule, onClose }) {
  const blocks = weekBlocksUTC(schedule.start_date, schedule.end_date)
  const monthLabel = schedule.hebrew_month
  const now = new Date()
  const producedOn = `${String(now.getDate()).padStart(2, '0')}.${String(now.getMonth() + 1).padStart(2, '0')}.${now.getFullYear()}`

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

      <div className="sticky top-0 z-10 flex items-center justify-between border-b border-border bg-white px-6 py-3 print:hidden">
        <div className="text-lg font-extrabold text-ink">תצוגה להדפסה — {monthLabel} {schedule.year}</div>
        <div className="flex gap-2">
          <Button size="md" variant="primary" onClick={() => window.print()}>
            הדפסה
          </Button>
          <Button size="md" variant="secondary" onClick={onClose}>
            סגור
          </Button>
        </div>
      </div>

      <div className="p-6">
        <h1 className="mb-0.5 text-center text-xl font-extrabold text-print-ink">
          לוח פעילות — {monthLabel} {schedule.year}
        </h1>
        <div className="mb-4 text-center text-2xs text-print-ink/60">הופק בתאריך {producedOn}</div>
        {blocks.map((week, i) => (
          <WeekBlock
            key={i}
            week={week}
            weeklyDefaults={schedule.weekly_defaults}
            exceptions={schedule.exceptions}
            anchorIso={schedule.alternation_anchor}
          />
        ))}
      </div>
    </div>,
    document.body
  )
}
