// Shared schedule helpers between MonthlyHours.jsx (the staff editor) and
// SchedulePrintSheet.jsx (the printable table) — kept in one place so the
// inherit/override merge rule can't drift between the two views.

// ---------- v2 category fields (אירועים / רחצה נפרדת / הודעות) ----------
// "label HH:MM-HH:MM; label HH:MM-HH:MM" — the same convention the AI
// agent's schedule actions parse (see agent_actions._parse_entries), so
// staff use one mental model whether they type it to the agent or here.

export function serializeEntries(entries) {
  if (!entries || entries.length === 0) return ''
  return entries.map((e) => (e.time ? `${e.label} ${e.time}` : e.label)).join('; ')
}

export function parseEntries(text) {
  const trimmed = (text || '').trim()
  if (!trimmed) return []
  return trimmed
    .split(';')
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => {
      const m = part.match(/^(.+?)(?:\s+(\d{1,2}:\d{2}-\d{1,2}:\d{2}))?$/)
      const label = (m?.[1] || part).trim()
      const time = m?.[2]
      return time ? { label, time } : { label }
    })
}

// Merges a weekday default with any exception override for display — same
// inherit/explicit-empty rule as schedule_render._resolve_day (Python): a
// category key absent from the exception inherits the default; present
// (including []) replaces it, which is how "אין רחצה נפרדת" is expressed.
export function resolveDay(weekdayDefault, exception) {
  if (exception?.closed) {
    return { closed: true, announcements: exception.announcements || [] }
  }
  const pick = (key) => (exception && exception[key] !== undefined ? exception[key] : weekdayDefault[key])
  return {
    closed: false,
    pool: exception?.pool ?? weekdayDefault.pool ?? '',
    gym: exception?.gym ?? weekdayDefault.gym ?? '',
    announcements: pick('announcements') || [],
    separate: pick('separate') || [],
    separateExplicit: Boolean(exception) && exception.separate !== undefined,
    events: pick('events') || [],
  }
}

export function entriesText(entries) {
  return (entries || []).map((e) => (e.time ? `${e.label} ${e.time}` : e.label)).join(', ')
}

// ---------- date iteration ----------
// UTC-based deliberately (Date.UTC + getUTCDay), never toISOString()/getDay()
// on a locally-parsed date — that mix is only correct at positive UTC
// offsets and "today" (a deferred, production-only feature) is exactly
// where it would silently break for anyone west of Israel.

export function toUTCDate(iso) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d))
}

export function addUTCDays(date, n) {
  const d = new Date(date)
  d.setUTCDate(d.getUTCDate() + n)
  return d
}

export function isoOfUTC(date) {
  return date.toISOString().slice(0, 10)
}

// "What calendar day is it right now, for the person at reception" — LOCAL
// date components, never toISOString() on a local Date (which reflects UTC
// and silently returns yesterday for any local time before 03:00 in
// Israel's UTC+3). Deliberately not UTC-based like the range helpers above:
// those iterate a fixed date range consistently; this answers "today" for
// a specific person in a specific timezone, which is a different question.
export function todayIsoLocal() {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

// Sunday-aligned week blocks covering [startIso, endIso], clipped at both
// ends — mirrors schedule_render.render_schedule_text's week grouping.
// Each block is always 7 slots (Sun..Sat); slots outside the range are null.
export function weekBlocksUTC(startIso, endIso) {
  const start = toUTCDate(startIso)
  const end = toUTCDate(endIso)
  const alignedStart = addUTCDays(start, -start.getUTCDay())
  const blocks = []
  let blockStart = alignedStart
  while (blockStart <= end) {
    const week = []
    for (let i = 0; i < 7; i++) {
      const d = addUTCDays(blockStart, i)
      week.push(d >= start && d <= end ? d : null)
    }
    blocks.push(week)
    blockStart = addUTCDays(blockStart, 7)
  }
  return blocks
}
