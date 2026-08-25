import { useEffect, useRef, useState } from 'react'
import { createNotice, deleteNotice, getNotices, updateNotice } from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER, SUGGESTION_COLOR } from '../SuggestionControls'
import { Textarea } from '../ui/Input'
import ConfirmButton from '../ui/ConfirmButton'

const PRIORITY_LABEL = { high: 'עדיפות גבוהה', normal: 'עדיפות רגילה' }

function formatExpiry(iso) {
  const [y, m, d] = iso.split('-')
  return `${d}.${m}.${y}`
}

function NoticeCard({ notice, onToggle, onEdit, onDelete, suggestion }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(notice.text)
  const [draftExpiry, setDraftExpiry] = useState(notice.expires_on || '')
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
            {notice.expires_on && (
              <span className="rounded-full bg-border-subtle px-2.5 py-0.5 text-2xs font-bold text-ink-subtle tabular-nums">
                עד {formatExpiry(notice.expires_on)}
              </span>
            )}
          </div>
          {editing ? (
            <div className="flex flex-col gap-2">
              <Textarea
                rows={1}
                autoFocus
                className="min-h-16 w-full text-base"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
              />
              <label className="flex items-center gap-2 text-xs text-ink-subtle">
                תפוגה אוטומטית (אופציונלי):
                <input
                  type="date"
                  value={draftExpiry}
                  onChange={(e) => setDraftExpiry(e.target.value)}
                  className="rounded-md border border-border px-2 py-1 text-xs"
                />
                {draftExpiry && (
                  <button
                    type="button"
                    onClick={() => setDraftExpiry('')}
                    className="text-ink-faint underline hover:text-ink-subtle"
                  >
                    נקה
                  </button>
                )}
              </label>
            </div>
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
                onEdit(notice, draft, draftExpiry)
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
          <ConfirmButton size="sm" onConfirm={() => onDelete(notice)} title="מחק הודעה לצמיתות" />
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
  const [note, setNote] = useState(null)
  const [adding, setAdding] = useState(false)
  const [draft, setDraft] = useState('')
  const [draftExpiry, setDraftExpiry] = useState('')
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  function refresh() {
    getNotices().then(setNotices).catch((e) => setError(e.message))
  }

  useEffect(refresh, [])

  async function handleAdd() {
    if (!draft.trim()) return
    try {
      await createNotice({ text: draft.trim(), priority: 'high', active: true, expires_on: draftExpiry || null })
      setDraft('')
      setDraftExpiry('')
      setAdding(false)
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  async function handleToggle(notice) {
    try {
      const result = await updateNotice(notice.id, { active: !notice.active })
      // Reactivating past the notice's own expiry date would otherwise get
      // silently flipped back off by the next expiry sweep — the button
      // would look like it did nothing. The backend clears the stale date
      // when that happens; say so, since a silent auto-correction is its
      // own kind of confusing.
      if (result.cleared_stale_expiry) {
        setNote('תאריך התפוגה שכבר עבר בוטל אוטומטית — אחרת ההודעה הייתה מושבתת שוב מיד.')
        setTimeout(() => setNote(null), 5000)
      }
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  async function handleEdit(notice, text, expiresOn) {
    try {
      const patch = { text }
      if (expiresOn) patch.expires_on = expiresOn
      else patch.clear_expiry = true
      await updateNotice(notice.id, patch)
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
      {note && <div className="mb-3 rounded-lg bg-primary-subtle px-3 py-2 text-sm text-primary">{note}</div>}

      {adding && (
        <div className="mb-4 rounded-xl border-[1.5px] border-primary bg-white p-4">
          <Textarea
            rows={1}
            autoFocus
            className="min-h-16 w-full text-base"
            placeholder="לדוגמה: הבריכה סגורה היום לתחזוקה עד השעה 14:00"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          <label className="mt-2 flex items-center gap-2 text-xs text-ink-subtle">
            תפוגה אוטומטית (אופציונלי — למשל הודעה שרלוונטית רק עד תאריך מסוים):
            <input
              type="date"
              value={draftExpiry}
              onChange={(e) => setDraftExpiry(e.target.value)}
              className="rounded-md border border-border px-2 py-1 text-xs"
            />
          </label>
          <div className="mt-2 flex gap-2">
            <button onClick={handleAdd} className="rounded-lg bg-ink px-4 py-2 text-sm font-bold text-white">
              פרסם הודעה
            </button>
            <button
              onClick={() => {
                setAdding(false)
                setDraft('')
                setDraftExpiry('')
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
