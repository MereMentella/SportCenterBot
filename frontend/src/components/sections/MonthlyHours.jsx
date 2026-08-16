import { useEffect, useRef, useState } from 'react'
import { getScheduleMonth, getScheduleMonths, publishSchedule, saveScheduleMonth } from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER } from '../SuggestionControls'
import SchedulePrintSheet from '../SchedulePrintSheet'
import {
  resolveDay, serializeEntries, parseEntries, todayIsoLocal,
  effectiveWeekdayDefault, weekParity, toUTCDate, addUTCDays, isoOfUTC,
} from '../../scheduleUtils'
import Icon from '../ui/Icon'
import Button from '../ui/Button'
import Switch from '../ui/Switch'
import { Textarea } from '../ui/Input'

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
      <Textarea
        rows={1}
        className="mb-2"
        placeholder='למשל: צום י"ז בתמוז'
        value={announcementsText}
        onChange={(e) => setAnnouncementsText(e.target.value)}
      />
      {!closed && (
        <>
          <label className="mb-1 block text-2xs font-bold text-ink-subtle">רחצה נפרדת</label>
          <Textarea
            rows={1}
            className="mb-2"
            placeholder="נשים 13:00-15:00; גברים 19:00-22:00 — השאירו ריק אם אין רחצה נפרדת היום"
            value={separateText}
            onChange={(e) => setSeparateText(e.target.value)}
          />
          <label className="mb-1 block text-2xs font-bold text-ink-subtle">אירועים (אימוני שחייה, אירובי מים, קייטנה)</label>
          <Textarea
            rows={1}
            className="mb-2"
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

// JS weekday (0=ראשון..6=שבת, matches HEBREW_WEEKDAYS above) -> the Python
// Mon=0..Sun=6 key weekly_defaults is actually stored under. Same mapping
// MonthlyHours' day rows already use inline; named here so the editor below
// and any future caller don't have to re-derive it.
const pyWeekdayKey = (jsWeekday) => String((jsWeekday + 6) % 7)

// This weekday's date within the calendar week that contains today (Sunday
// as day 0) — e.g. for jsWeekday=3 (Wednesday) it's this week's Wednesday,
// whether that already passed or is still ahead. Used only to show staff
// which of the two alternating values is live *right now*, without ever
// naming the underlying "week A/B" mechanism.
function thisWeekOccurrenceIso(jsWeekday) {
  const today = toUTCDate(todayIsoLocal())
  const sunday = addUTCDays(today, -today.getUTCDay())
  return isoOfUTC(addUTCDays(sunday, jsWeekday))
}

// Alternation is the automatic default now (2026-08-16) — no per-row opt-in.
// This single field always shows and edits *this week's* actual רחצה נפרדת
// value; which stored slot (separate vs separate_b) that maps to is decided
// by anchorIso + parity, same as the day list and print sheet. Saving only
// ever writes the slot that's live *this week* — the other slot (last
// week's, or next week's) is left completely untouched, so a fix made now
// never overwrites whatever's independently stored for the other week (see
// scheduleUtils.effectiveWeekdayDefault for the mirror/freeze rule).
function WeeklyDefaultRow({ jsWeekday, entry, anchorIso, onSave }) {
  const isSecondActive = Boolean(anchorIso) && weekParity(thisWeekOccurrenceIso(jsWeekday), anchorIso) === 1
  const activeNow = effectiveWeekdayDefault(entry, thisWeekOccurrenceIso(jsWeekday), anchorIso)

  const [pool, setPool] = useState(entry.pool || '')
  const [gym, setGym] = useState(entry.gym || '')
  const [announcementsText, setAnnouncementsText] = useState(serializeEntries(entry.announcements))
  const [eventsText, setEventsText] = useState(serializeEntries(entry.events))
  const [separateText, setSeparateText] = useState(serializeEntries(activeNow.separate))
  const [saved, setSaved] = useState(false)

  return (
    <div className="grid items-start gap-2 border-t border-border-subtle px-4.5 py-3 text-sm" style={{ gridTemplateColumns: '70px 1fr 1fr 1fr 1fr 60px' }}>
      <div className="pt-1.5 font-bold text-ink">{HEBREW_WEEKDAYS[jsWeekday]}</div>
      <div className="flex flex-col gap-1">
        <input
          className="rounded-lg border border-border px-2 py-1 text-xs tabular-nums"
          placeholder="שעות בריכה"
          value={pool}
          onChange={(e) => setPool(e.target.value)}
        />
        <input
          className="rounded-lg border border-border px-2 py-1 text-xs tabular-nums"
          placeholder="שעות חדר כושר"
          value={gym}
          onChange={(e) => setGym(e.target.value)}
        />
      </div>
      <Textarea
        rows={1}
        size="sm"
        placeholder="רחצה נפרדת"
        value={separateText}
        onChange={(e) => setSeparateText(e.target.value)}
      />
      <div className="flex flex-col gap-1">
        <Textarea
          rows={1}
          size="sm"
          placeholder="אירועים"
          value={eventsText}
          onChange={(e) => setEventsText(e.target.value)}
        />
        <Textarea
          rows={1}
          size="sm"
          placeholder="הודעות"
          value={announcementsText}
          onChange={(e) => setAnnouncementsText(e.target.value)}
        />
      </div>
      <div className="pt-1">
        <button
          onClick={() => {
            const typed = parseEntries(separateText)
            onSave({
              pool,
              gym,
              announcements: parseEntries(announcementsText),
              events: parseEntries(eventsText),
              separate: isSecondActive ? entry.separate ?? null : typed,
              separate_b: isSecondActive ? typed : entry.separate_b ?? null,
            })
            setSaved(true)
            setTimeout(() => setSaved(false), 1500)
          }}
          className="rounded-lg bg-ink px-2.5 py-1 text-2xs font-bold text-white"
        >
          {saved ? 'נשמר ✓' : 'שמור'}
        </button>
      </div>
    </div>
  )
}

// ראשון is the reference day for the top-level flip switch's label: in the
// real pattern it only ever carries a single gender (never both, unlike
// רביעי), so its currently-active label answers "is this a men's week or a
// women's week" unambiguously.
function currentWeekGenderLabel(schedule) {
  if (!schedule.alternation_anchor) return null
  const sundayEntry = schedule.weekly_defaults[pyWeekdayKey(0)] || {}
  const active = effectiveWeekdayDefault(sundayEntry, thisWeekOccurrenceIso(0), schedule.alternation_anchor)
  const label = active.separate?.[0]?.label
  return label === 'גברים' || label === 'נשים' ? label : null
}

function WeeklyDefaultsEditor({ schedule, onSaveWeekday, onToggleWeek }) {
  const [open, setOpen] = useState(false)
  const genderLabel = currentWeekGenderLabel(schedule)

  return (
    <div className="mb-4 overflow-hidden rounded-xl border border-border bg-white shadow-[0_1px_2px_rgba(3,53,85,0.04)]">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-4.5 py-3 text-right text-sm font-bold text-ink hover:bg-surface"
      >
        <span className="flex items-center gap-2">
          <Icon name="chevronDown" className={`h-4 w-4 transition-transform ${open ? '' : '-rotate-90'}`} />
          ברירות מחדל שבועיות
        </span>
      </button>
      {open && (
        <div className="border-t border-border-subtle">
          <p className="px-4.5 pt-3 text-2xs text-ink-subtle">
            השעות הקבועות של כל יום בשבוע. רחצה נפרדת מתחלפת אוטומטית מגדר בין שבועות — שינוי כאן חל על כל החודשים שמשתמשים בברירת המחדל הזו, לא רק על החודש הנוכחי.
          </p>
          {genderLabel && (
            <div className="px-4.5 pt-2.5">
              <Switch
                checked={genderLabel === 'גברים'}
                onChange={onToggleWeek}
                label={`שבוע ${genderLabel} — לחצו כדי להחליף`}
              />
            </div>
          )}
          <div className="mt-1">
            {[0, 1, 2, 3, 4, 5, 6].map((jsWeekday) => (
              <WeeklyDefaultRow
                // Remounts (fresh local state from props) whenever the
                // global flip switch moves the anchor — the row's own
                // saves never touch the anchor, so this never interrupts
                // someone mid-edit in another row.
                key={`${jsWeekday}-${schedule.alternation_anchor}`}
                jsWeekday={jsWeekday}
                entry={schedule.weekly_defaults[pyWeekdayKey(jsWeekday)] || {}}
                anchorIso={schedule.alternation_anchor}
                onSave={(value) => onSaveWeekday(pyWeekdayKey(jsWeekday), value)}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

export default function MonthlyHours() {
  const { proposal, status, error: proposalError, approve, reject } = usePendingProposal()
  const [months, setMonths] = useState(null) // [{key, hebrew_month, year, is_published, is_current}]
  const [monthKey, setMonthKey] = useState(null)
  const [schedule, setSchedule] = useState(null)
  const [error, setError] = useState(null)
  const [editingDate, setEditingDate] = useState(null)
  const [saveMsg, setSaveMsg] = useState(null)
  const [printing, setPrinting] = useState(false)
  const todayRowRef = useRef(null)
  const scrolledForMonthRef = useRef(null)
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  // Same isoDate() convention used for exception keys/anchors below, so
  // "today" compares apples-to-apples against each row's `iso` — doubles as
  // visible proof of date-awareness for the pitch demo. LOCAL date, not
  // isoDate(new Date()) — that goes through toISOString() (UTC) and would
  // highlight the wrong row for any local time before 03:00 in Israel.
  const todayIso = todayIsoLocal()

  useEffect(() => {
    getScheduleMonths()
      .then((list) => {
        setMonths(list)
        setMonthKey((list.find((m) => m.is_current) || list[0])?.key ?? null)
      })
      .catch((e) => setError(e.message))
  }, [])

  useEffect(() => {
    if (!monthKey) return
    setSchedule(null)
    getScheduleMonth(monthKey)
      .then(setSchedule)
      .catch((e) => setError(e.message))
  }, [monthKey])

  // Scroll today's row into view once per month LOAD — not on every
  // schedule mutation. `schedule` gets a new object reference on every
  // save (a weekday default, a day exception, the alternation-week
  // toggle), and this effect used to key on `schedule` itself, so any of
  // those mid-session edits silently yanked the view back down to today's
  // row. Keying the "already scrolled" flag on monthKey instead means it
  // fires exactly once when a month's data first arrives, and again only
  // if the user switches to a different month — never on an in-place edit.
  // Sections remount on tab switch (Dashboard keys on activeSection), so a
  // fresh mount's null ref still re-scrolls the first time the tab reopens.
  useEffect(() => {
    if (schedule && todayRowRef.current && scrolledForMonthRef.current !== monthKey) {
      scrollToAnchor(todayRowRef.current)
      scrolledForMonthRef.current = monthKey
    }
  }, [schedule, monthKey])

  if (error) return <div className="text-base text-danger">שגיאה: {error}</div>
  if (!months || !schedule) return <div className="text-base text-ink-subtle">טוען לוח זמנים...</div>

  const days = daysInRange(schedule.start_date, schedule.end_date)
  const monthIsCurrent = months.find((m) => m.key === monthKey)?.is_current
  const monthIsPublished = months.find((m) => m.key === monthKey)?.is_published
  const monthIndex = months.findIndex((m) => m.key === monthKey)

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
      await saveScheduleMonth(monthKey, next)
      setSaveMsg('נשמר')
    } catch (e) {
      setError(e.message)
    }
  }

  // Same autosave-as-draft contract as setException above — a weekly
  // default is still just part of this month's draft until "פרסם".
  async function setWeekdayDefault(pyKey, value) {
    const next = structuredClone(schedule)
    next.weekly_defaults[pyKey] = value
    setSchedule(next)
    try {
      await saveScheduleMonth(monthKey, next)
      setSaveMsg('נשמר')
    } catch (e) {
      setError(e.message)
    }
  }

  // Shifting the anchor by exactly one week flips which calendar weeks
  // resolve to A vs B (see scheduleUtils.weekParity) without touching the
  // two-week cycle itself — staff never need to reason about the anchor
  // date directly, just "swap which week we're in right now."
  async function toggleAlternationWeek() {
    if (!schedule.alternation_anchor) return
    const next = structuredClone(schedule)
    next.alternation_anchor = isoOfUTC(addUTCDays(toUTCDate(next.alternation_anchor), 7))
    setSchedule(next)
    try {
      await saveScheduleMonth(monthKey, next)
      setSaveMsg('נשמר')
    } catch (e) {
      setError(e.message)
    }
  }

  async function handlePublish() {
    try {
      await saveScheduleMonth(monthKey, schedule)
      await publishSchedule(monthKey)
      setSaveMsg('פורסם ועודכן אצל הבוט')
      // Publishing one month never unpublishes another — each is independent.
      setMonths((prev) => prev.map((m) => (m.key === monthKey ? { ...m, is_published: true } : m)))
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <div>
      {printing && <SchedulePrintSheet schedule={schedule} onClose={() => setPrinting(false)} />}
      <div className="mb-1 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <button
            disabled={monthIndex <= 0}
            onClick={() => setMonthKey(months[monthIndex - 1].key)}
            className="rounded-lg border border-border bg-surface px-2.5 py-1 text-xs font-bold text-ink-muted hover:bg-border disabled:opacity-40 disabled:hover:bg-surface"
          >
            → חודש קודם
          </button>
          <button
            disabled={monthIndex < 0 || monthIndex >= months.length - 1}
            onClick={() => setMonthKey(months[monthIndex + 1].key)}
            className="rounded-lg border border-border bg-surface px-2.5 py-1 text-xs font-bold text-ink-muted hover:bg-border disabled:opacity-40 disabled:hover:bg-surface"
          >
            חודש הבא ←
          </button>
        </div>
        <h1 className="m-0 text-2xl font-extrabold">
          טבלת שעות חודשית — {schedule.hebrew_month} {schedule.year}
        </h1>
        <div className="flex items-center gap-2">
          {saveMsg && (
            <span className="flex items-center gap-1 text-sm font-bold text-success">
              <Icon name="check" className="h-4 w-4" />
              {saveMsg}
            </span>
          )}
          <Button size="md" variant="dark" icon="printer" onClick={() => setPrinting(true)}>
            הדפסה / PDF
          </Button>
          <Button size="md" variant="primary" onClick={handlePublish}>
            פרסם ועדכן את הבוט
          </Button>
        </div>
      </div>
      <p className="m-0 mb-3 text-base text-ink-muted">
        ברירת המחדל מבוססת על שעות השבוע הרגילות — עריכה נדרשת רק לימים שחורגים ממנה. עריכות ימים נשמרות אוטומטית כטיוטה; "פרסם" שולח את הלוח הנוכחי לבוט.
      </p>

      {!monthIsPublished && (
        <div className="mb-5 flex items-start gap-2 rounded-lg border border-warning-border bg-warning-bg px-4 py-2.5 text-sm font-bold text-warning">
          <Icon name="warning" className="mt-0.5 h-4 w-4" />
          <span>החודש הזה עדיין לא פורסם אצל הבוט — הוא טיוטה בלבד עד "פרסם".
          {monthIsCurrent && ' זהו החודש הנוכחי.'}</span>
        </div>
      )}

      {proposal?.anchor?.kind === 'schedule_publish' && (
        <div className="mb-5">
          <ScheduleSuggestion proposal={proposal} pending={pending} spanClass="" />
        </div>
      )}

      <WeeklyDefaultsEditor
        schedule={schedule}
        onSaveWeekday={setWeekdayDefault}
        onToggleWeek={toggleAlternationWeek}
      />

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
          const rawWeekdayDefault = schedule.weekly_defaults[String((weekday + 6) % 7)] || {}
          const weekdayDefault = effectiveWeekdayDefault(rawWeekdayDefault, iso, schedule.alternation_anchor)
          const exception = schedule.exceptions[iso]
          const isEditing = editingDate === iso
          const resolved = resolveDay(weekdayDefault, exception)
          const isToday = iso === todayIso

          return (
            <div
              key={iso}
              ref={isToday ? todayRowRef : null}
              className={`grid gap-2 border-t border-border-subtle px-4.5 py-3 text-sm ${isToday ? 'bg-primary/10' : ''}`}
              style={{ gridTemplateColumns: '100px 90px 1fr 90px' }}
            >
              <div className={`tabular-nums ${isToday ? 'font-extrabold text-ink' : 'font-semibold'}`}>
                {d.getDate()}.{d.getMonth() + 1}
                {isToday && <span className="mr-1.5 rounded-full bg-primary px-1.5 py-0.5 text-2xs font-bold text-white">היום</span>}
              </div>
              <div className={isToday ? 'font-bold text-ink' : 'text-ink-subtle'}>{HEBREW_WEEKDAYS[weekday]}</div>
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
