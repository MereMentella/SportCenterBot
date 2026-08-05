import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { getRoster, getRosterWeek, saveRosterWeek, saveRoster, generateRosterWeek } from '../../api'
import { resolveCellText, weekDatesUTC, shiftWeek, todaySundayIso, HEBREW_WEEKDAYS_UTC } from '../../rosterUtils'
import RosterPrintSheet from '../RosterPrintSheet'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER } from '../SuggestionControls'

function RosterCellSuggestion({ proposal, pending }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div ref={ref} className="col-span-9 rounded-lg border px-3 py-2.5" style={{ background: SUGGESTION_BG, borderColor: SUGGESTION_BORDER }}>
      <div className="text-xs"><SuggestionDiff before={proposal.before} after={proposal.after} /></div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

// Deliberately basic: a full UI/UX pass on this app happens after the
// roster feature lands. This is the manual grid + notes editor, the AI
// generate flow, and agent-swap anchoring on the same week state.

// The AI (roster_parse.py) only ever turns notes into constraints or
// clarifying questions — it never assigns anyone to anything. The actual
// grid fill comes back from roster_solver.py (deterministic) via this same
// /generate endpoint, so what's rendered here is always code-computed, not
// model-authored — same principle as the staff agent's preview()s.
function QuestionsPanel({ questions, onSubmit, onCancel, submitting }) {
  const [drafts, setDrafts] = useState(() => Object.fromEntries(questions.map((q, i) => [i, ''])))

  return (
    <div className="mb-3 rounded-xl border border-primary bg-surface p-4">
      <div className="mb-2.5 text-sm font-bold text-ink">
        צריך/ה כמה הבהרות לפני שאפשר לשבץ בביטחון:
      </div>
      <div className="flex flex-col gap-2.5">
        {questions.map((q, i) => (
          <div key={i}>
            <div className="mb-1 text-xs font-semibold text-ink-muted">{q.worker_name}: {q.question}</div>
            <input
              value={drafts[i]}
              onChange={(e) => setDrafts({ ...drafts, [i]: e.target.value })}
              className="w-full rounded-lg border border-border bg-white px-2.5 py-1.5 text-sm focus-visible:border-primary"
              placeholder="תשובה..."
            />
          </div>
        ))}
      </div>
      <div className="mt-3 flex gap-2">
        <button
          disabled={submitting}
          onClick={() => onSubmit(questions.map((q, i) => ({ question: q.question, answer: drafts[i] })))}
          className="rounded-lg bg-ink px-3.5 py-1.5 text-xs font-bold text-white disabled:opacity-40"
        >
          {submitting ? 'משבץ…' : 'שלח תשובות ושבץ'}
        </button>
        <button onClick={onCancel} className="rounded-lg px-3.5 py-1.5 text-xs font-bold text-ink-subtle hover:text-ink-muted">
          ביטול
        </button>
      </div>
    </div>
  )
}

function Switch({ checked, onChange, label }) {
  return (
    <label className="flex cursor-pointer items-center gap-2.5 text-sm text-ink">
      <span
        role="switch"
        aria-checked={checked}
        tabIndex={0}
        onClick={() => onChange(!checked)}
        onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), onChange(!checked))}
        className="relative inline-flex h-5.5 w-9.5 shrink-0 items-center rounded-full transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        style={{ background: checked ? 'var(--color-danger)' : 'var(--color-border)' }}
      >
        <span
          className="inline-block h-4 w-4 rounded-full bg-white shadow-[0_1px_2px_rgba(3,53,85,0.2)] transition-transform"
          style={{ transform: checked ? 'translateX(-18px)' : 'translateX(-2px)' }}
        />
      </span>
      {label}
    </label>
  )
}

function ClearWeekDialog({ onConfirm, onCancel, clearing }) {
  const [alsoNotes, setAlsoNotes] = useState(false)

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
      <div className="w-full max-w-sm rounded-xl border border-border bg-white p-5 shadow-[0_8px_24px_rgba(3,53,85,0.18)]">
        <div className="mb-1.5 text-base font-extrabold text-ink">לנקות את הטבלה?</div>
        <p className="m-0 mb-4 text-sm text-ink-muted">
          כל השיבוצים בשבוע זה יימחקו. אי אפשר לבטל את הפעולה.
        </p>
        <div className="mb-5 rounded-lg border border-border-subtle bg-surface px-3 py-2.5">
          <Switch checked={alsoNotes} onChange={setAlsoNotes} label="למחוק גם את ההערות לשבוע הזה" />
        </div>
        <div className="flex justify-end gap-2">
          <button
            onClick={onCancel}
            disabled={clearing}
            className="rounded-lg border border-border bg-white px-3.5 py-1.5 text-sm font-bold text-ink-subtle hover:bg-surface disabled:opacity-50"
          >
            ביטול
          </button>
          <button
            onClick={() => onConfirm(alsoNotes)}
            disabled={clearing}
            className="rounded-lg bg-danger px-3.5 py-1.5 text-sm font-bold text-white hover:bg-danger-hover disabled:opacity-50"
          >
            {clearing ? 'מנקה…' : 'נקה טבלה'}
          </button>
        </div>
      </div>
    </div>,
    document.body
  )
}

function CellInput({ value, onChange, onBlur }) {
  return (
    <input
      value={value}
      onChange={(e) => onChange(e.target.value)}
      onBlur={onBlur}
      placeholder="—"
      className="w-full rounded-md border border-border bg-white px-1.5 py-1 text-center text-2xs tabular-nums focus-visible:border-primary"
    />
  )
}

export default function Shifts() {
  const [roster, setRoster] = useState(null)
  const [sunday, setSunday] = useState(todaySundayIso())
  const [week, setWeek] = useState(null)
  const [error, setError] = useState(null)
  const [saving, setSaving] = useState(false)
  const [expandedWorker, setExpandedWorker] = useState(null)
  const [printing, setPrinting] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [questions, setQuestions] = useState(null)
  const [generateError, setGenerateError] = useState(null)
  const [clearDialogOpen, setClearDialogOpen] = useState(false)
  const [clearing, setClearing] = useState(false)
  const { proposal, status, error: proposalError, approve, reject } = usePendingProposal()
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  useEffect(() => {
    getRoster().then(setRoster).catch((e) => setError(e.message))
  }, [])

  useEffect(() => {
    setWeek(null)
    setQuestions(null)
    setGenerateError(null)
    getRosterWeek(sunday).then(setWeek).catch((e) => setError(e.message))
  }, [sunday])

  if (error) return <div className="text-sm text-danger">{error}</div>
  if (!roster || !week) return <div className="text-sm text-ink-subtle">טוען משמרות...</div>

  const dates = weekDatesUTC(sunday)
  const activeWorkers = roster.workers.filter((w) => w.active)
  // Bounded to exactly two weeks — this tool is for building the immediate
  // upcoming week's roster, done at most a week ahead. No open-ended
  // history browsing; if a manager wants past weeks kept, they export the
  // file themselves rather than the app persisting a browsable archive.
  const minSunday = todaySundayIso()
  const maxSunday = shiftWeek(minSunday, 1)
  const weekIsEmpty = Object.values(week.assignments).every((days) => Object.keys(days || {}).length === 0)

  function updateWeek(next) {
    setWeek(next)
  }

  async function persist(next) {
    setSaving(true)
    try {
      await saveRosterWeek(sunday, next)
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  function setCell(workerId, iso, text) {
    const trimmed = text.trim()
    const next = { ...week, assignments: { ...week.assignments } }
    const days = { ...(next.assignments[workerId] || {}) }
    if (!trimmed) {
      delete days[iso]
    } else {
      // Free typing resolves to a custom cell — picking an existing slot's
      // exact time/label is handled by the agent (roster_cell_set); manual
      // typing here is always the simplest, most permissive shape.
      days[iso] = { custom: trimmed }
    }
    next.assignments[workerId] = days
    updateWeek(next)
    return next
  }

  function setWeeklyNote(workerId, text) {
    const next = { ...week, weekly_notes: { ...week.weekly_notes, [workerId]: text } }
    updateWeek(next)
    return next
  }

  async function handleGenerate(answers) {
    setGenerating(true)
    setGenerateError(null)
    try {
      const result = await generateRosterWeek(sunday, answers)
      if (result.status === 'questions') {
        setQuestions(result.questions)
      } else {
        setQuestions(null)
        setWeek({
          ...week,
          assignments: result.assignments,
          solver_notes: result.solver_notes,
          unfilled: result.unfilled,
          conflicts: result.conflicts,
        })
      }
    } catch (e) {
      setGenerateError(e.message)
    } finally {
      setGenerating(false)
    }
  }

  async function handleClearWeek(alsoNotes) {
    setClearing(true)
    try {
      const next = {
        ...week,
        assignments: {},
        ...(alsoNotes ? { weekly_notes: {} } : {}),
        solver_notes: [],
        unfilled: [],
        conflicts: [],
      }
      await saveRosterWeek(sunday, next)
      setWeek(next)
      setClearDialogOpen(false)
    } catch (e) {
      setError(e.message)
    } finally {
      setClearing(false)
    }
  }

  return (
    <div>
      {clearDialogOpen && (
        <ClearWeekDialog
          clearing={clearing}
          onConfirm={handleClearWeek}
          onCancel={() => setClearDialogOpen(false)}
        />
      )}
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">משמרות קבלה</h1>
        <div className="flex items-center gap-2">
          <button
            disabled={sunday === minSunday}
            onClick={() => setSunday(shiftWeek(sunday, -1))}
            className="rounded-lg border border-border bg-surface px-2.5 py-1 text-xs font-bold text-ink-muted hover:bg-border disabled:opacity-40 disabled:hover:bg-surface"
          >
            → שבוע קודם
          </button>
          <span className="text-sm font-bold tabular-nums">
            {dates[0].getUTCDate()}.{dates[0].getUTCMonth() + 1} – {dates[6].getUTCDate()}.{dates[6].getUTCMonth() + 1}.{dates[6].getUTCFullYear()}
          </span>
          <button
            disabled={sunday === maxSunday}
            onClick={() => setSunday(shiftWeek(sunday, 1))}
            className="rounded-lg border border-border bg-surface px-2.5 py-1 text-xs font-bold text-ink-muted hover:bg-border disabled:opacity-40 disabled:hover:bg-surface"
          >
            שבוע הבא ←
          </button>
          <button
            disabled={generating}
            onClick={() => handleGenerate(null)}
            className="rounded-lg bg-primary px-3 py-1.5 text-xs font-bold text-ink hover:bg-primary-hover disabled:opacity-40"
          >
            {generating ? 'משבץ…' : 'בקש מה-AI לשבץ'}
          </button>
          <button
            onClick={() => setPrinting(true)}
            className="rounded-lg border border-border bg-surface px-3 py-1.5 text-xs font-bold text-ink-muted hover:bg-border"
          >
            תצוגה להדפסה
          </button>
          <button
            disabled={weekIsEmpty}
            onClick={() => setClearDialogOpen(true)}
            className="rounded-lg border border-danger-border bg-white px-3 py-1.5 text-xs font-bold text-danger hover:bg-danger-bg disabled:opacity-40 disabled:hover:bg-white"
          >
            נקה טבלה
          </button>
        </div>
      </div>

      {printing && (
        <RosterPrintSheet roster={roster} sunday={sunday} week={week} onClose={() => setPrinting(false)} />
      )}
      <p className="m-0 mb-5 text-sm text-ink-muted">
        טבלת שיבוץ שבועית לצוות הקבלה. {saving && <span className="text-ink-subtle">שומר…</span>}
      </p>

      {generateError && (
        <div className="mb-3 rounded-lg border border-danger-border bg-danger-bg px-3.5 py-2.5 text-xs text-danger">{generateError}</div>
      )}
      {questions && (
        <QuestionsPanel
          questions={questions}
          submitting={generating}
          onSubmit={handleGenerate}
          onCancel={() => setQuestions(null)}
        />
      )}
      {week.solver_notes?.length > 0 && (
        <div className="mb-3 rounded-lg border border-border bg-surface px-3.5 py-2.5 text-xs text-ink-subtle">
          {week.solver_notes.map((note, i) => <div key={i}>{note}</div>)}
        </div>
      )}
      {week.unfilled?.length > 0 && (
        <div className="mb-3 rounded-lg border border-warning bg-surface-raised px-3.5 py-2.5 text-xs text-warning">
          {week.unfilled.length} משמרות לא מכוסות השבוע.
        </div>
      )}
      {week.conflicts?.length > 0 && (
        <div className="mb-3 rounded-lg border border-danger-border bg-danger-bg px-3.5 py-2.5 text-xs text-danger">
          {week.conflicts.length} שיבוצים סותרים זמינות שצוינה.
        </div>
      )}

      <div className="overflow-x-auto rounded-xl border border-border bg-white shadow-[0_1px_2px_rgba(3,53,85,0.04)]">
        <div className="grid" style={{ gridTemplateColumns: '130px repeat(7, minmax(90px, 1fr)) 220px' }}>
          <div className="border-b border-border bg-surface px-3 py-2 text-2xs font-bold text-ink-muted">עובד/ת</div>
          {dates.map((d, i) => (
            <div key={i} className="border-b border-border bg-surface px-1.5 py-2 text-center text-2xs font-bold text-ink-muted tabular-nums">
              {HEBREW_WEEKDAYS_UTC[d.getUTCDay()]} {d.getUTCDate()}.{d.getUTCMonth() + 1}
            </div>
          ))}
          <div className="border-b border-border bg-surface px-3 py-2 text-2xs font-bold text-ink-muted">הערות לשבוע</div>

          {activeWorkers.map((w) => {
            const isExpanded = expandedWorker === w.id
            return (
              <div key={w.id} className="contents">
                <button
                  type="button"
                  onClick={() => setExpandedWorker(isExpanded ? null : w.id)}
                  className="border-b border-border-subtle px-3 py-2 text-right text-sm font-semibold hover:bg-surface-raised"
                >
                  {w.name}
                </button>
                {dates.map((d, i) => {
                  const iso = d.toISOString().slice(0, 10)
                  const cell = week.assignments[w.id]?.[iso]
                  return (
                    <div key={i} className="border-b border-border-subtle px-1 py-1.5">
                      <CellInput
                        value={resolveCellText(cell, roster.shift_slots)}
                        onChange={(text) => setCell(w.id, iso, text)}
                        onBlur={() => persist(week)}
                      />
                    </div>
                  )
                })}
                <div className="border-b border-border-subtle px-2 py-1.5">
                  <input
                    value={week.weekly_notes[w.id] || ''}
                    onChange={(e) => setWeeklyNote(w.id, e.target.value)}
                    onBlur={() => persist(week)}
                    placeholder="הערה לשבוע הזה..."
                    className="w-full rounded-md border border-border bg-white px-2 py-1 text-2xs focus-visible:border-primary"
                  />
                </div>
                {proposal?.anchor?.kind === 'roster_cell' && proposal.anchor.worker_id === w.id && (
                  <RosterCellSuggestion proposal={proposal} pending={pending} />
                )}
                {proposal?.anchor?.kind === 'roster_worker' && proposal.anchor.worker_id === w.id && (
                  <RosterCellSuggestion proposal={proposal} pending={pending} />
                )}
                {isExpanded && (
                  <div className="col-span-9 border-b border-border-subtle bg-surface-raised px-4 py-2.5">
                    <label className="mb-1 block text-2xs font-bold text-ink-subtle">העדפות קבועות (כלליות, לא רק לשבוע זה)</label>
                    <GeneralNotesEditor
                      worker={w}
                      roster={roster}
                      onSaved={(nextRoster) => {
                        setRoster(nextRoster)
                        setExpandedWorker(null)
                      }}
                      onError={setError}
                    />
                  </div>
                )}
              </div>
            )
          })}
        </div>
      </div>
    </div>
  )
}

function GeneralNotesEditor({ worker, roster, onSaved, onError }) {
  const [text, setText] = useState(worker.general_notes)
  const [saving, setSaving] = useState(false)
  const dirty = text !== worker.general_notes

  async function save() {
    setSaving(true)
    try {
      const nextRoster = {
        ...roster,
        workers: roster.workers.map((w) => (w.id === worker.id ? { ...w, general_notes: text } : w)),
      }
      await saveRoster(nextRoster)
      onSaved(nextRoster)
    } catch (e) {
      onError(e.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="flex gap-2">
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={2}
        placeholder='למשל: "לא יכול לפני 16:00 — עבודה במשרד"'
        className="min-h-14 w-full resize-y rounded-lg border border-border bg-white px-2.5 py-1.5 text-xs focus-visible:border-primary"
      />
      <button
        disabled={!dirty || saving}
        onClick={save}
        className="h-fit shrink-0 rounded-lg bg-ink px-3 py-1.5 text-xs font-bold text-white disabled:opacity-40"
      >
        {saving ? 'שומר…' : 'שמור'}
      </button>
    </div>
  )
}
