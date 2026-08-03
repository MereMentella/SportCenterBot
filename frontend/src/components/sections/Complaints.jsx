import { useEffect, useRef, useState } from 'react'
import { getComplaints, updateComplaint, editComplaintDetails } from '../../api'
import { useRole } from '../../RoleContext'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG } from '../SuggestionControls'

const TOPIC_COLOR = { 'בריכה': 'var(--color-primary)', 'חד"כ': 'var(--color-accent-orange)', 'אחר': 'var(--color-ink-faint)' }

function ComplaintSuggestion({ proposal, pending }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div ref={ref} className="col-span-6 rounded-lg px-3 py-2.5" style={{ background: SUGGESTION_BG }}>
      <div className="text-xs"><SuggestionDiff before={proposal.before} after={proposal.after} /></div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

function Chevron({ open }) {
  return (
    <svg
      viewBox="0 0 16 16"
      className="h-3 w-3 shrink-0 text-ink-faint transition-transform duration-150"
      style={{ transform: open ? 'rotate(90deg)' : 'rotate(0deg)' }}
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M6 3l5 5-5 5" />
    </svg>
  )
}

function MetaField({ label, value }) {
  return (
    <div>
      <div className="text-2xs font-bold uppercase tracking-wide text-ink-faint">{label}</div>
      <div className="text-xs text-ink tabular-nums">{value || '—'}</div>
    </div>
  )
}

function ComplaintDetailsPanel({ complaint, isManager, onClose, onSaved, onError }) {
  const [draft, setDraft] = useState(complaint.details)
  const [saving, setSaving] = useState(false)
  const dirty = draft.trim() !== '' && draft !== complaint.details

  async function handleSave() {
    setSaving(true)
    try {
      await editComplaintDetails(complaint.row, draft.trim())
      onSaved()
    } catch (e) {
      onError(e.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="col-span-6 rounded-xl border border-primary bg-surface p-4">
      <div className="mb-3 grid grid-cols-2 gap-x-4 gap-y-2.5 sm:grid-cols-5">
        <MetaField label="מס' לקוח" value={complaint.customer_id} />
        <MetaField label="תאריך פנייה" value={complaint.date_raised} />
        <MetaField label="נרשם ע״י" value={complaint.logged_by} />
        <MetaField label="הועבר לטיפול" value={complaint.assigned_date} />
        <MetaField label="טופל ע״י" value={complaint.handled_by} />
      </div>
      <textarea
        className="min-h-24 w-full resize-y whitespace-pre-wrap break-words rounded-lg border border-border bg-white px-3 py-2 text-sm leading-relaxed text-ink focus-visible:border-primary disabled:bg-surface-raised disabled:text-ink-subtle"
        value={draft}
        readOnly={!isManager}
        disabled={!isManager}
        onChange={(e) => setDraft(e.target.value)}
        rows={4}
      />
      <div className="mt-2.5 flex gap-2">
        {isManager && (
          <button
            disabled={!dirty || saving}
            onClick={handleSave}
            className="rounded-lg bg-ink px-3.5 py-1.5 text-xs font-bold text-white disabled:opacity-40"
          >
            {saving ? 'שומר…' : 'שמור פירוט'}
          </button>
        )}
        <button onClick={onClose} className="rounded-lg px-3.5 py-1.5 text-xs font-bold text-ink-subtle hover:text-ink-muted">
          סגור
        </button>
      </div>
    </div>
  )
}

function TriageActions({ complaint, onAction }) {
  const [busy, setBusy] = useState(false)

  async function run(action) {
    setBusy(true)
    try {
      await onAction(complaint, action)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex gap-1.5">
      <button
        disabled={busy}
        onClick={() => run('assign')}
        title="העבר לטיפול הקבלה"
        className="rounded-lg border border-border bg-surface px-2.5 py-1 text-2xs font-bold text-ink-muted hover:bg-border disabled:opacity-40"
      >
        העבר לקבלה
      </button>
      <button
        disabled={busy}
        onClick={() => run('handled')}
        title="סמן כטופל"
        className="rounded-lg bg-success px-2.5 py-1 text-2xs font-bold text-white hover:bg-success-hover disabled:opacity-40"
      >
        טופל
      </button>
      <button
        disabled={busy}
        onClick={() => run('dismiss')}
        title="לא פנייה אמיתית"
        className="rounded-lg border border-danger-border bg-white px-2.5 py-1 text-2xs font-bold text-danger hover:bg-danger-bg disabled:opacity-40"
      >
        דחה
      </button>
    </div>
  )
}

export default function Complaints() {
  const { role } = useRole()
  const { proposal, status, error: proposalError, approve, reject } = usePendingProposal()
  const [complaints, setComplaints] = useState(null)
  const [error, setError] = useState(null)
  const [openOnly, setOpenOnly] = useState(true)
  const [expandedRow, setExpandedRow] = useState(null)
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  function refresh() {
    getComplaints()
      .then(setComplaints)
      .catch((e) => setError(e.message))
  }

  useEffect(refresh, [])

  async function handleAction(complaint, action) {
    try {
      await updateComplaint(complaint.row, { action })
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  const visible = complaints?.filter((c) => (openOnly ? !c.resolution : true))
  const openCount = complaints?.filter((c) => !c.resolution).length

  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">פניות ציבור</h1>
        {complaints && (
          <label className="flex items-center gap-2 text-sm font-semibold text-ink-muted">
            <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} />
            רק פניות פתוחות ({openCount})
          </label>
        )}
      </div>
      <p className="m-0 mb-5 text-sm text-ink-muted">
        פניות שנרשמו על ידי הבוט מפניות חברים, ישירות מגיליון פניות ציבור החי.
        {role !== 'manager' && ' טיפול בפניות פתוחות מוגבל לתפקיד מנהל.'}
      </p>

      {error && <div className="mb-3 text-sm text-danger">{error}</div>}
      {!complaints && !error && <div className="text-sm text-ink-subtle">טוען פניות...</div>}

      {complaints && (
        <div className="overflow-hidden rounded-xl border border-border bg-white shadow-[0_1px_2px_rgba(3,53,85,0.04)]">
          <div
            className="grid items-center gap-2 bg-surface px-4.5 py-3 text-2xs font-bold text-ink-muted"
            style={{ gridTemplateColumns: '110px 110px 80px 1fr 130px 220px' }}
          >
            <div>שם</div>
            <div>טלפון</div>
            <div>תחום</div>
            <div>פירוט</div>
            <div>סטטוס</div>
            <div>פעולות</div>
          </div>
          {visible.map((c) => {
            const isExpanded = expandedRow === c.row
            return (
              <div
                key={c.row}
                className="grid items-center gap-2 border-t border-border-subtle px-4.5 py-3 text-sm hover:bg-surface-raised"
                style={{ gridTemplateColumns: '110px 110px 80px 1fr 130px 220px' }}
              >
                <div className="font-semibold">{c.customer_name || '—'}</div>
                <div className="text-ink-subtle tabular-nums">{c.customer_phone || '—'}</div>
                <div className="flex items-center gap-1.5">
                  <span className="h-1.75 w-1.75 rounded-full" style={{ background: TOPIC_COLOR[c.topic] || 'var(--color-ink-faint)' }} />
                  {c.topic || 'אחר'}
                </div>
                <button
                  type="button"
                  title={c.details}
                  onClick={() => setExpandedRow(isExpanded ? null : c.row)}
                  className="flex min-w-0 items-center gap-1.5 truncate text-right text-ink-subtle hover:text-ink-muted"
                >
                  <Chevron open={isExpanded} />
                  <span className="truncate">{c.details}</span>
                </button>
                <div>
                  {c.resolution ? (
                    <span className="rounded-full bg-success-bg px-2.5 py-0.5 text-2xs font-bold text-success">
                      טופל ({c.resolved_date})
                    </span>
                  ) : (
                    <span className="rounded-full bg-danger-bg px-2.5 py-0.5 text-2xs font-bold text-danger">
                      פתוח
                    </span>
                  )}
                </div>
                <div>
                  {c.resolution ? (
                    <span className="text-xs text-ink-subtle">{c.resolution}</span>
                  ) : role === 'manager' ? (
                    <TriageActions complaint={c} onAction={handleAction} />
                  ) : (
                    <span className="text-xs text-ink-subtle">ממתין לטיפול מנהל</span>
                  )}
                </div>
                {isExpanded && (
                  <ComplaintDetailsPanel
                    complaint={c}
                    isManager={role === 'manager'}
                    onClose={() => setExpandedRow(null)}
                    onSaved={() => {
                      refresh()
                      setExpandedRow(null)
                    }}
                    onError={setError}
                  />
                )}
                {proposal?.anchor?.kind === 'complaint' && proposal.anchor.row === c.row && (
                  <ComplaintSuggestion proposal={proposal} pending={pending} />
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
