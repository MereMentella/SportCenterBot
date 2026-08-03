import { useEffect, useRef, useState } from 'react'
import { getSchedule, publishSchedule, saveSchedule } from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER } from '../SuggestionControls'
import SchedulePrintSheet from '../SchedulePrintSheet'
import { resolveDay, serializeEntries, parseEntries } from '../../scheduleUtils'

const HEBREW_WEEKDAYS = { 0: 'ראשון', 1: 'שני', 2: 'שלישי', 3: 'רביעי', 4: 'חמישי', 5: 'שישי', 6: 'שבת' }

function ScheduleSuggestion({ proposal, pending, spanClass = 'col-span-4' }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div ref={ref} className={`${spanClass} rounded-lg border px-3 py-2.5`} style={{ background: SUGGESTION_BG, borderColor: SUGGESTION_BORDER }}>
      <div className="text-xs"><SuggestionDiff before={proposal.before} after={proposal.after} /></div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

function daysInRange(startIso, endIso) {
  const start = new Date(startIso)
  const end = new Date(endIso)
  const days = []
  for (let d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) {
    days.push(new Date(d))
  }
  return days
}

function isoDate(d) {
  return d.toISOString().slice(0, 10)
}

function EntryList({ entries }) {
  return <>{entries.map((e) => (e.time ? `${e.label} ${e.time}` : e.label)).join(', ')}</>
}

function DayEditor({ weekdayDefault, exception, onSave, onClose }) {
  const resolved = resolveDay(weekdayDefault, exception)
  const [pool, setPool] = useState(resolved.pool)
  const [gym, setGym] = useState(resolved.gym)
  const [closed, setClosed] = useState(resolved.closed)
  const [announcementsText, setAnnouncementsText] = useState(serializeEntries(resolved.announcements))
  const [separateText, setSeparateText] = useState(serializeEntries(resolved.separate))
  const [eventsText, setEventsText] = useState(serializeEntries(resolved.events))

  return (
    <div className="col-span-4 rounded-xl border border-primary bg-surface p-3.5">
      <div className="mb-2 flex items-center gap-2">
        <input type="checkbox" checked={closed} onChange={(e) => setClosed(e.target.checked)} />
        <span className="text-sm font-bold">סגור ביום זה</span>
      </div>
      {!closed && (
        <div className="mb-2 flex gap-2">
          <input
            className="w-32 rounded-lg border border-border px-2 py-1 text-sm tabular-nums"
            placeholder="שעות בריכה"
            value={pool}
            onChange={(e) => setPool(e.target.value)}
          />
          <input
            className="w-32 rounded-lg border border-border px-2 py-1 text-sm tabular-nums"
            placeholder="שעות חדר כושר"
            value={gym}
            onChange={(e) => setGym(e.target.value)}
          />
        </div>
      )}
      <label className="mb-1 block text-2xs font-bold text-ink-subtle">הודעות ליום זה</label>
      <input
        className="mb-2 w-full rounded-lg border border-border px-2 py-1 text-sm"
        placeholder='למשל: צום י"ז בתמוז'
        value={announcementsText}
        onChange={(e) => setAnnouncementsText(e.target.value)}
      />
      {!closed && (
        <>
          <label className="mb-1 block text-2xs font-bold text-ink-subtle">רחצה נפרדת</label>
          <input
            className="mb-2 w-full rounded-lg border border-border px-2 py-1 text-sm"
            placeholder="נשים 13:00-15:00; גברים 19:00-22:00 — השאירו ריק אם אין רחצה נפרדת היום"
            value={separateText}
            onChange={(e) => setSeparateText(e.target.value)}
          />
          <label className="mb-1 block text-2xs font-bold text-ink-subtle">אירועים (אימוני שחייה, אירובי מים, קייטנה)</label>
          <input
            className="mb-2 w-full rounded-lg border border-border px-2 py-1 text-sm"
            placeholder="אימוני שחייה 16:00-22:00; אירובי מים 07:00-07:45"
            value={eventsText}
            onChange={(e) => setEventsText(e.target.value)}
          />
        </>
      )}
      <div className="flex gap-2">
        <button
          onClick={() => {
            const announcements = parseEntries(announcementsText)
            onSave(
              closed
                ? { closed: true, announcements }
                : {
                    pool,
                    gym,
                    announcements,
                    separate: parseEntries(separateText),
                    events: parseEntries(eventsText),
                  }
            )
            onClose()
          }}
          className="rounded-lg bg-ink px-3 py-1.5 text-xs font-bold text-white"
        >
          שמור חריגה
        </button>
        <button
          onClick={() => {
            onSave(null) // clear exception, back to weekly default
            onClose()
          }}
          className="rounded-lg border border-border px-3 py-1.5 text-xs font-bold text-ink-subtle"
        >
          אפס לברירת מחדל
        </button>
        <button onClick={onClose} className="rounded-lg px-3 py-1.5 text-xs font-bold text-ink-subtle">
          ביטול
        </button>
      </div>
    </div>
  )
}

export default function MonthlyHours() {
  const { proposal, status, error: proposalError, approve, reject } = usePendingProposal()
  const [schedule, setSchedule] = useState(null)
  const [error, setError] = useState(null)
  const [editingDate, setEditingDate] = useState(null)
  const [saveMsg, setSaveMsg] = useState(null)
  const [printing, setPrinting] = useState(false)
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  useEffect(() => {
    getSchedule()
      .then(setSchedule)
      .catch((e) => setError(e.message))
  }, [])

  if (error) return <div className="text-base text-danger">שגיאה: {error}</div>
  if (!schedule) return <div className="text-base text-ink-subtle">טוען לוח זמנים...</div>

  const days = daysInRange(schedule.start_date, schedule.end_date)

  // schedule_weekly_default_set has no single natural row (it's a per-day
  // table) — anchor on the first visible day matching that weekday.
  const weeklyDefaultAnchorDate =
    proposal?.anchor?.kind === 'weekly_default'
      ? days.find((d) => (d.getDay() + 6) % 7 === proposal.anchor.weekday)
      : null
  const weeklyDefaultAnchorIso = weeklyDefaultAnchorDate ? isoDate(weeklyDefaultAnchorDate) : null

  // Manual day edits autosave immediately (draft-only — does NOT publish;
  // see handlePublish). Compute `next` explicitly rather than reading
  // `schedule` state after setSchedule, so the save always persists exactly
  // what's about to render, not a stale closure.
  async function setException(dateIso, value) {
    const next = structuredClone(schedule)
    if (value === null) {
      delete next.exceptions[dateIso]
    } else {
      next.exceptions[dateIso] = value
    }
    setSchedule(next)
    try {
      await saveSchedule(next)
      setSaveMsg('נשמר')
    } catch (e) {
      setError(e.message)
    }
  }

  async function handlePublish() {
    try {
      await saveSchedule(schedule)
      await publishSchedule()
      setSaveMsg('פורסם ועודכן אצל הבוט')
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <div>
      {printing && <SchedulePrintSheet schedule={schedule} onClose={() => setPrinting(false)} />}
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">
          טבלת שעות חודשית — {schedule.hebrew_month} {schedule.year}
        </h1>
        <div className="flex items-center gap-2">
          {saveMsg && <span className="text-sm font-bold text-success">✓ {saveMsg}</span>}
          <button
            onClick={() => setPrinting(true)}
            className="rounded-lg bg-ink px-3.5 py-2 text-sm font-bold text-white hover:opacity-90"
          >
            הדפסה / PDF
          </button>
          <a
            href="/api/schedule/export"
            className="rounded-lg border border-border bg-white px-3.5 py-2 text-sm font-bold text-ink-muted hover:bg-surface"
          >
            ייצוא טקסט (לבוט)
          </a>
          <button
            onClick={handlePublish}
            className="rounded-lg bg-primary px-3.5 py-2 text-sm font-bold text-ink hover:bg-primary-hover"
          >
            פרסם ועדכן את הבוט
          </button>
        </div>
      </div>
      <p className="m-0 mb-5 text-base text-ink-muted">
        ברירת המחדל מבוססת על שעות השבוע הרגילות — עריכה נדרשת רק לימים שחורגים ממנה. עריכות ימים נשמרות אוטומטית כטיוטה; "פרסם" שולח את הלוח הנוכחי לבוט.
      </p>

      {proposal?.anchor?.kind === 'schedule_publish' && (
        <div className="mb-5">
          <ScheduleSuggestion proposal={proposal} pending={pending} spanClass="" />
        </div>
      )}

      <div className="overflow-hidden rounded-xl border border-border bg-white shadow-[0_1px_2px_rgba(3,53,85,0.04)]">
        <div
          className="grid gap-2 bg-surface px-4.5 py-3 text-2xs font-bold text-ink-muted"
          style={{ gridTemplateColumns: '100px 90px 1fr 90px' }}
        >
          <div>תאריך</div>
          <div>יום</div>
          <div>שעות</div>
          <div></div>
        </div>
        {days.map((d) => {
          const iso = isoDate(d)
          const weekday = d.getDay()
          const weekdayDefault = schedule.weekly_defaults[String((weekday + 6) % 7)] || {}
          const exception = schedule.exceptions[iso]
          const isEditing = editingDate === iso
          const resolved = resolveDay(weekdayDefault, exception)

          return (
            <div key={iso} className="grid gap-2 border-t border-border-subtle px-4.5 py-3 text-sm" style={{ gridTemplateColumns: '100px 90px 1fr 90px' }}>
              <div className="font-semibold tabular-nums">{d.getDate()}.{d.getMonth() + 1}</div>
              <div className="text-ink-subtle">{HEBREW_WEEKDAYS[weekday]}</div>
              <div>
                {resolved.closed ? (
                  <span className="font-bold text-danger">
                    סגור{resolved.announcements.length > 0 && <> — <EntryList entries={resolved.announcements} /></>}
                  </span>
                ) : (
                  <div>
                    <span className="font-bold text-ink tabular-nums">
                      בריכה {resolved.pool || '—'} · חדר כושר {resolved.gym || '—'}
                    </span>
                    {resolved.announcements.length > 0 && (
                      <div className="text-2xs text-ink-subtle"><EntryList entries={resolved.announcements} /></div>
                    )}
                    {resolved.separate.length > 0 ? (
                      <div className="text-2xs text-ink-subtle">רחצה נפרדת - <EntryList entries={resolved.separate} /></div>
                    ) : resolved.separateExplicit ? (
                      <div className="text-2xs text-ink-subtle">אין רחצה נפרדת</div>
                    ) : null}
                    {resolved.events.length > 0 && (
                      <div className="text-2xs text-ink-subtle"><EntryList entries={resolved.events} /></div>
                    )}
                  </div>
                )}
              </div>
              <div>
                <button
                  onClick={() => setEditingDate(isEditing ? null : iso)}
                  className="rounded-lg border border-border bg-surface px-2.5 py-1 text-2xs font-bold text-ink-muted hover:bg-border"
                >
                  ערוך
                </button>
              </div>
              {isEditing && (
                <DayEditor
                  weekdayDefault={weekdayDefault}
                  exception={exception}
                  onSave={(value) => setException(iso, value)}
                  onClose={() => setEditingDate(null)}
                />
              )}
              {proposal?.anchor?.kind === 'schedule_day' && proposal.anchor.date === iso && (
                <ScheduleSuggestion proposal={proposal} pending={pending} />
              )}
              {iso === weeklyDefaultAnchorIso && (
                <ScheduleSuggestion proposal={proposal} pending={pending} />
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
