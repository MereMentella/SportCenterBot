import { useEffect, useRef, useState } from 'react'
import { getScheduleMonth, getScheduleMonths, publishSchedule, saveScheduleMonth } from '../../api'
import { usePendingProposal, scrollToAnchor, prefersReducedMotion } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER } from '../SuggestionControls'
import SchedulePrintSheet from '../SchedulePrintSheet'
import {
  resolveDay, serializeEntries, parseEntries, todayIsoLocal,
  effectiveWeekdayDefault, weekParity, toUTCDate, addUTCDays, isoOfUTC,
} from '../../scheduleUtils'
import Alert from '../ui/Alert'
import Badge from '../ui/Badge'
import Icon from '../ui/Icon'
import Button from '../ui/Button'
import Card from '../ui/Card'
import Switch from '../ui/Switch'
import Input, { Textarea } from '../ui/Input'

const HEBREW_WEEKDAYS = { 0: 'ראשון', 1: 'שני', 2: 'שלישי', 3: 'רביעי', 4: 'חמישי', 5: 'שישי', 6: 'שבת' }

const DAY_GRID_COLS = '100px 90px 1fr 90px'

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

// How far `scroller` must scroll to center `rowEl`, clamped to the
// scroller's real scrollable range. Shared by the auto-scroll-to-today
// effect and the "חזור להיום" button's visibility/click, so the two can
// never disagree about whether jumping to today would actually move
// anything — a ~0 result means centering is already achieved OR
// impossible (the row sits within half a viewport of either end), which
// is exactly when the button must not render (see standing rule: no
// clickable control that does nothing).
function centerOffset(scroller, rowEl) {
  const r = rowEl.getBoundingClientRect()
  const c = scroller.getBoundingClientRect()
  const desired = scroller.scrollTop + (r.top + r.height / 2) - (c.top + c.height / 2)
  const max = scroller.scrollHeight - scroller.clientHeight
  return Math.max(0, Math.min(desired, max)) - scroller.scrollTop
}

// Loading placeholder matching the real table's shape, for both first paint
// and a month switch — same rationale as Complaints.jsx's skeleton: nothing
// should jump when the data lands.
function HoursSkeleton() {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <Card padding="none" className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <div className="grid shrink-0 gap-2 bg-surface px-4.5 py-3" style={{ gridTemplateColumns: DAY_GRID_COLS }}>
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="h-2.5 w-10 animate-pulse rounded bg-surface-sunken" />
          ))}
        </div>
        <div className="min-h-0 flex-1 overflow-hidden">
          {Array.from({ length: 8 }).map((_, i) => (
            <div key={i} className="grid items-center gap-2 border-t border-border-subtle px-4.5 py-3" style={{ gridTemplateColumns: DAY_GRID_COLS }}>
              {Array.from({ length: 4 }).map((_, j) => (
                <div key={j} className="h-3.5 animate-pulse rounded bg-surface-sunken" />
              ))}
            </div>
          ))}
        </div>
      </Card>
    </div>
  )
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
      <div className="mb-2.5">
        <Switch checked={closed} onChange={setClosed} label="סגור ביום זה" tone="danger" />
      </div>
      {!closed && (
        <div className="mb-2 flex gap-2">
          <div className="w-32">
            <Input size="sm" placeholder="שעות בריכה" value={pool} onChange={(e) => setPool(e.target.value)} />
          </div>
          <div className="w-32">
            <Input size="sm" placeholder="שעות חדר כושר" value={gym} onChange={(e) => setGym(e.target.value)} />
          </div>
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
        <Button
          size="sm"
          variant="dark"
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
        >
          שמור חריגה
        </Button>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => {
            onSave(null) // clear exception, back to weekly default
            onClose()
          }}
        >
          אפס לברירת מחדל
        </Button>
        <Button size="sm" variant="ghost" onClick={onClose}>
          ביטול
        </Button>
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

  // Read-first screen — defaults are edited rarely, so this saves on blur
  // instead of a per-row button (there were 7, one per weekday, permanently
  // visible). Reads the four fields' *current* local state at blur time, so
  // tabbing across fields in one row just means an extra save call, not a
  // lost edit. Payload shape is untouched from the original click handler —
  // the separate/separate_b alternation split here is subtle and correct,
  // only the trigger moved.
  function commit() {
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
  }

  return (
    <div className="grid items-start gap-2 border-t border-border-subtle px-4.5 py-3 text-sm" style={{ gridTemplateColumns: '70px 1fr 1fr 1fr 1fr 60px' }}>
      <div className="pt-1.5 font-bold text-ink">{HEBREW_WEEKDAYS[jsWeekday]}</div>
      <div className="flex flex-col gap-1.5">
        <div>
          <div className="mb-0.5 text-2xs font-bold text-ink-faint">בריכה</div>
          <Input size="xs" placeholder="שעות בריכה" value={pool} onChange={(e) => setPool(e.target.value)} onBlur={commit} />
        </div>
        <div>
          <div className="mb-0.5 text-2xs font-bold text-ink-faint">חדר כושר</div>
          <Input size="xs" placeholder="שעות חדר כושר" value={gym} onChange={(e) => setGym(e.target.value)} onBlur={commit} />
        </div>
      </div>
      <Textarea
        rows={1}
        size="sm"
        placeholder="רחצה נפרדת"
        value={separateText}
        onChange={(e) => setSeparateText(e.target.value)}
        onBlur={commit}
      />
      <div className="flex flex-col gap-1.5">
        <div>
          <div className="mb-0.5 text-2xs font-bold text-ink-faint">אירועים</div>
          <Textarea rows={1} size="sm" placeholder="אירועים" value={eventsText} onChange={(e) => setEventsText(e.target.value)} onBlur={commit} />
        </div>
        <div>
          <div className="mb-0.5 text-2xs font-bold text-ink-faint">הודעות</div>
          <Textarea
            rows={1}
            size="sm"
            placeholder="הודעות"
            value={announcementsText}
            onChange={(e) => setAnnouncementsText(e.target.value)}
            onBlur={commit}
          />
        </div>
      </div>
      <div className="pt-1.5 text-2xs font-bold text-success">{saved ? 'נשמר ✓' : ''}</div>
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
    <Card padding="none" className="mb-4 overflow-hidden">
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
        <div className="max-h-[45vh] overflow-y-auto border-t border-border-subtle">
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
          <div
            className="mt-2 grid gap-2 px-4.5 text-2xs font-bold uppercase tracking-wide text-ink-faint"
            style={{ gridTemplateColumns: '70px 1fr 1fr 1fr 1fr 60px' }}
          >
            <div>יום</div>
            <div>שעות</div>
            <div>רחצה נפרדת</div>
            <div>אירועים והודעות</div>
            <div></div>
          </div>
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
    </Card>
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
  const [canJumpToToday, setCanJumpToToday] = useState(false)
  const todayRowRef = useRef(null)
  const tableScrollRef = useRef(null)
  const scrolledForMonthRef = useRef(null)
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }
  const monthIsCurrent = months?.find((m) => m.key === monthKey)?.is_current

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

  // Scroll (the table, not the page) to center today's row once per month
  // LOAD — not on every schedule mutation, and never for a non-current
  // month. `schedule` gets a new object reference on every save (a weekday
  // default, a day exception, the alternation-week toggle); keying only on
  // `monthKey` for the "already scrolled" flag means an in-place edit never
  // re-triggers this.
  //
  // The `schedule.start_date.slice(0, 7) !== monthKey` guard is the fix for
  // the actual bug this replaced: on a month switch, React runs this effect
  // in the same commit as the fetch effect below, while `schedule` is still
  // the OUTGOING month's data — without the guard it scrolled to the old
  // month's today row (a home-screen jump on every month click) and then
  // poisoned `scrolledForMonthRef` so the new month never scrolled either.
  // `start_date[:7]` is the backend's own month-key definition
  // (schedule_render._month_key), so this is an exact match, not a guess.
  useEffect(() => {
    if (!schedule || !monthIsCurrent) return
    if (schedule.start_date.slice(0, 7) !== monthKey) return
    if (scrolledForMonthRef.current === monthKey) return
    const scroller = tableScrollRef.current
    const rowEl = todayRowRef.current
    if (!scroller || !rowEl) return
    scroller.scrollTo({
      top: scroller.scrollTop + centerOffset(scroller, rowEl),
      behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    })
    scrolledForMonthRef.current = monthKey
  }, [schedule, monthKey, monthIsCurrent])

  // Tracks whether jumping to today would actually move the table, so the
  // "חזור להיום" pill only ever renders when clicking it does something —
  // see centerOffset's comment. Depends on `schedule` (not just `monthKey`)
  // so it re-attaches once the new month's row actually mounts, instead of
  // measuring a detached node left over from the outgoing month.
  useEffect(() => {
    const scroller = tableScrollRef.current
    const rowEl = todayRowRef.current
    if (!scroller || !rowEl) {
      setCanJumpToToday(false)
      return
    }
    function check() {
      setCanJumpToToday(Math.abs(centerOffset(scroller, rowEl)) > 4)
    }
    check()
    scroller.addEventListener('scroll', check, { passive: true })
    return () => scroller.removeEventListener('scroll', check)
  }, [schedule, monthKey])

  if (error) return <Alert tone="danger">שגיאה: {error}</Alert>
  if (!months || !schedule) return <HoursSkeleton />

  const days = daysInRange(schedule.start_date, schedule.end_date)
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
    <div className="flex h-full min-h-0 flex-col">
      {printing && <SchedulePrintSheet schedule={schedule} onClose={() => setPrinting(false)} />}

      <div className="mb-2 flex shrink-0 items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">טבלת שעות חודשית</h1>
        <div className="flex items-center gap-2">
          {saveMsg && (
            <span className="flex items-center gap-1 text-sm font-bold text-success">
              <Icon name="check" className="h-4 w-4" />
              {saveMsg}
            </span>
          )}
          <Button size="md" variant="primary" icon="printer" onClick={() => setPrinting(true)}>
            הדפסה / PDF
          </Button>
          <Button size="md" variant="secondary" onClick={handlePublish}>
            פרסם ועדכן את הבוט
          </Button>
        </div>
      </div>

      <div className="mb-3 flex shrink-0 items-center gap-2">
        <Button
          size="sm"
          variant="secondary"
          icon="chevronRight"
          disabled={monthIndex <= 0}
          onClick={() => setMonthKey(months[monthIndex - 1].key)}
        >
          חודש קודם
        </Button>
        <span className="min-w-32 text-center text-sm font-bold text-ink">
          {schedule.hebrew_month} {schedule.year}
        </span>
        <Button
          size="sm"
          variant="secondary"
          iconEnd="chevronLeft"
          disabled={monthIndex < 0 || monthIndex >= months.length - 1}
          onClick={() => setMonthKey(months[monthIndex + 1].key)}
        >
          חודש הבא
        </Button>
      </div>

      <p className="m-0 mb-3 shrink-0 text-base text-ink-muted">
        ברירת המחדל מבוססת על שעות השבוע הרגילות — עריכה נדרשת רק לימים שחורגים ממנה. עריכות ימים נשמרות אוטומטית כטיוטה; "פרסם" שולח את הלוח הנוכחי לבוט.
      </p>

      {!monthIsPublished && (
        <Alert tone="warning" className="mb-5 shrink-0">
          החודש הזה עדיין לא פורסם אצל הבוט — הוא טיוטה בלבד עד "פרסם".
          {monthIsCurrent && ' זהו החודש הנוכחי.'}
        </Alert>
      )}

      {proposal?.anchor?.kind === 'schedule_publish' && (
        <div className="mb-5 shrink-0">
          <ScheduleSuggestion proposal={proposal} pending={pending} spanClass="" />
        </div>
      )}

      <div className="shrink-0">
        <WeeklyDefaultsEditor
          schedule={schedule}
          onSaveWeekday={setWeekdayDefault}
          onToggleWeek={toggleAlternationWeek}
        />
      </div>

      <Card padding="none" className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <div className="grid shrink-0 gap-2 bg-surface px-4.5 py-3 text-2xs font-bold text-ink-muted" style={{ gridTemplateColumns: DAY_GRID_COLS }}>
          <div>תאריך</div>
          <div>יום</div>
          <div>שעות</div>
          <div></div>
        </div>
        <div ref={tableScrollRef} className="min-h-0 flex-1 overflow-y-auto">
        {days.map((d, idx) => {
          const iso = isoDate(d)
          const weekday = d.getDay()
          const rawWeekdayDefault = schedule.weekly_defaults[String((weekday + 6) % 7)] || {}
          const weekdayDefault = effectiveWeekdayDefault(rawWeekdayDefault, iso, schedule.alternation_anchor)
          const exception = schedule.exceptions[iso]
          const isException = Boolean(exception)
          const isEditing = editingDate === iso
          const resolved = resolveDay(weekdayDefault, exception)
          const isToday = iso === todayIso
          const isWeekStart = weekday === 0 && idx !== 0
          const rowBg = resolved.closed ? 'bg-danger-bg' : isToday ? 'bg-primary/10' : ''

          return (
            <div
              key={iso}
              ref={isToday ? todayRowRef : null}
              className={`group grid gap-2 px-4.5 py-3 text-sm ${isWeekStart ? 'border-t-2 border-border' : 'border-t border-border-subtle'} ${rowBg}`}
              style={{ gridTemplateColumns: DAY_GRID_COLS }}
            >
              <div className={`flex items-center gap-1.5 tabular-nums ${isToday ? 'font-extrabold text-ink' : 'font-semibold'}`}>
                {d.getDate()}.{d.getMonth() + 1}
                {isToday && <span className="rounded-full bg-primary px-1.5 py-0.5 text-2xs font-bold text-white">היום</span>}
                {isException && <Badge tone="warning">חריגה</Badge>}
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
              <div
                className={`flex justify-end transition-opacity duration-150 group-hover:opacity-100 focus-within:opacity-100 ${isEditing ? 'opacity-100' : 'opacity-0'}`}
              >
                <Button size="xs" variant="secondary" onClick={() => setEditingDate(isEditing ? null : iso)}>
                  ערוך
                </Button>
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
      </Card>

      {monthIsCurrent && canJumpToToday && (
        // A floating pill rather than a routed-through-Button control — a
        // fixed-position FAB is a different shape than an inline action and
        // doesn't fit Button's inline-flex sizing contract, but it reuses
        // the same dark/white token pairing as Button's "dark" variant.
        // Gated on canJumpToToday (see centerOffset) rather than a raw
        // visibility check, so it never renders when clicking it would be a
        // no-op — non-current month, today already centered, or today's row
        // unreachable by centering (near the very top/bottom of the month).
        <button
          type="button"
          onClick={() => {
            const scroller = tableScrollRef.current
            const rowEl = todayRowRef.current
            if (!scroller || !rowEl) return
            scroller.scrollTo({
              top: scroller.scrollTop + centerOffset(scroller, rowEl),
              behavior: prefersReducedMotion() ? 'auto' : 'smooth',
            })
          }}
          className="fixed bottom-8 end-10 z-10 flex items-center gap-1.5 rounded-full bg-ink px-4 py-2.5 text-xs font-bold text-white shadow-lg hover:bg-ink-hover"
        >
          <Icon name="calendar" className="h-3.5 w-3.5" />
          חזור להיום
        </button>
      )}
    </div>
  )
}
