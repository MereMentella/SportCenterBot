import { useEffect, useRef, useState } from 'react'
import { createNotice, deleteNotice, getNotices, updateNotice } from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER, SUGGESTION_COLOR } from '../SuggestionControls'

const PRIORITY_LABEL = { high: 'עדיפות גבוהה', normal: 'עדיפות רגילה' }

function NoticeCard({ notice, onToggle, onEdit, onDelete, suggestion }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(notice.text)
  const ref = useRef(null)

  useEffect(() => {
    if (suggestion) scrollToAnchor(ref.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [Boolean(suggestion)])

  return (
    <div
      ref={ref}
      className="rounded-xl border-[1.5px] bg-white px-5 py-4.5 shadow-[0_1px_2px_rgba(3,53,85,0.04)]"
      style={{ borderColor: suggestion ? SUGGESTION_COLOR : notice.active ? 'var(--color-primary)' : 'var(--color-border)' }}
    >
      <div className="flex items-start justify-between gap-4">
        <div className="flex-1">
          <div className="mb-1.5 flex items-center gap-2">
            <span
              className={`rounded-full px-2.5 py-0.5 text-2xs font-bold ${
                notice.active ? 'bg-success-bg text-success' : 'bg-border-subtle text-ink-subtle'
              }`}
            >
              {notice.active ? 'פעיל' : 'לא פעיל'}
            </span>
            <span className="text-2xs text-ink-subtle tabular-nums">
              {PRIORITY_LABEL[notice.priority] || notice.priority} · עודכן: {notice.created_at}
            </span>
          </div>
          {editing ? (
            <textarea
              autoFocus
              className="min-h-16 w-full resize-y rounded-lg border border-border px-2 py-1.5 text-base"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
          ) : (
            <div className="text-base font-semibold leading-relaxed">{notice.text}</div>
          )}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-2">
          <button
            onClick={() => onToggle(notice)}
            className={`rounded-lg px-3.5 py-1.5 text-xs font-bold ${
              notice.active
                ? 'border border-border bg-surface text-ink-muted hover:bg-border'
                : 'bg-primary text-white hover:bg-primary-hover'
            }`}
          >
            {notice.active ? 'השבת' : 'הפעל'}
          </button>
          {editing ? (
            <button
              onClick={() => {
                onEdit(notice, draft)
                setEditing(false)
              }}
              className="rounded-lg bg-ink px-3.5 py-1.5 text-xs font-bold text-white"
            >
              שמור
            </button>
          ) : (
            <button
              onClick={() => setEditing(true)}
              className="rounded-lg border border-border bg-surface px-3.5 py-1.5 text-xs font-bold text-ink-muted hover:bg-border"
            >
              ערוך
            </button>
          )}
          <button
            onClick={() => onDelete(notice)}
            className="rounded-lg border border-danger-border bg-white px-3.5 py-1.5 text-xs font-bold text-danger hover:bg-danger-bg"
          >
            מחק
          </button>
        </div>
      </div>
      {suggestion && (
        <div className="mt-3 rounded-lg px-3 py-2.5" style={{ background: SUGGESTION_BG }}>
          <div className="text-xs"><SuggestionDiff before={suggestion.before} after={suggestion.after} /></div>
          <SuggestionControls {...suggestion} />
        </div>
      )}
    </div>
  )
}

function GhostNoticeCard({ proposal, pending }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])

  return (
    <div
      ref={ref}
      className="rounded-xl border-[1.5px] border-dashed bg-white px-5 py-4.5"
      style={{ borderColor: SUGGESTION_BORDER, background: SUGGESTION_BG }}
    >
      <div className="mb-1.5 flex items-center gap-2">
        <span className="rounded-full px-2.5 py-0.5 text-2xs font-bold text-white" style={{ background: SUGGESTION_COLOR }}>
          הצעה חדשה
        </span>
      </div>
      <div className="text-base font-semibold leading-relaxed" style={{ color: SUGGESTION_COLOR }}>
        {proposal.after}
      </div>
      <div className="mt-3">
        <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
      </div>
    </div>
  )
}

export default function SpecialInstructions() {
  const { proposal, status, error: proposalError, approve, reject } = usePendingProposal()
  const [notices, setNotices] = useState(null)
  const [error, setError] = useState(null)
  const [adding, setAdding] = useState(false)
  const [draft, setDraft] = useState('')
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  function refresh() {
    getNotices().then(setNotices).catch((e) => setError(e.message))
  }

  useEffect(refresh, [])

  async function handleAdd() {
    if (!draft.trim()) return
    try {
      await createNotice({ text: draft.trim(), priority: 'high', active: true })
      setDraft('')
      setAdding(false)
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  async function handleToggle(notice) {
    try {
      await updateNotice(notice.id, { active: !notice.active })
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  async function handleEdit(notice, text) {
    try {
      await updateNotice(notice.id, { text })
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  async function handleDelete(notice) {
    try {
      await deleteNotice(notice.id)
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">הודעות מיוחדות</h1>
        <button
          onClick={() => setAdding((v) => !v)}
          className="rounded-lg bg-primary px-4 py-2.5 text-sm font-bold text-white hover:bg-primary-hover"
        >
          + הודעה חדשה
        </button>
      </div>
      <p className="m-0 mb-5 text-sm text-ink-muted">
        הודעות פעילות גוברות על כל תוכן אחר במאגר הידע — הבוט מציית להן באופן מוחלט (למשל: מגרש סגור לשיפוצים, מצב חירום).
      </p>
      {error && <div className="mb-3 text-sm text-danger">{error}</div>}

      {adding && (
        <div className="mb-4 rounded-xl border-[1.5px] border-primary bg-white p-4">
          <textarea
            autoFocus
            className="min-h-16 w-full resize-y rounded-lg border border-border px-2 py-1.5 text-base"
            placeholder="לדוגמה: הבריכה סגורה היום לתחזוקה עד השעה 14:00"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          <div className="mt-2 flex gap-2">
            <button onClick={handleAdd} className="rounded-lg bg-ink px-4 py-2 text-sm font-bold text-white">
              פרסם הודעה
            </button>
            <button
              onClick={() => {
                setAdding(false)
                setDraft('')
              }}
              className="rounded-lg border border-border px-4 py-2 text-sm font-bold text-ink-subtle"
            >
              ביטול
            </button>
          </div>
        </div>
      )}

      <div className="flex flex-col gap-3">
        {proposal?.anchor?.kind === 'notice_new' && <GhostNoticeCard proposal={proposal} pending={pending} />}
        {notices?.map((n) => (
          <NoticeCard
            key={n.id}
            notice={n}
            onToggle={handleToggle}
            onEdit={handleEdit}
            onDelete={handleDelete}
            suggestion={
              proposal?.anchor?.kind === 'notice' && proposal.anchor?.id === n.id
                ? { before: proposal.before, after: proposal.after, warnings: proposal.warnings, destructive: proposal.destructive, ...pending }
                : null
            }
          />
        ))}
      </div>
    </div>
  )
}
