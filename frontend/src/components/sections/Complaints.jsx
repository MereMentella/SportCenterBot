import { useEffect, useMemo, useRef, useState } from 'react'
import {
  getComplaints, getComplaintMonths, updateComplaint, updateComplaintFields,
  createComplaint, deleteComplaint,
} from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER, SUGGESTION_COLOR } from '../SuggestionControls'
import Badge from '../ui/Badge'
import Button from '../ui/Button'
import Card from '../ui/Card'
import ConfirmButton from '../ui/ConfirmButton'
import Dialog from '../ui/Dialog'
import Icon from '../ui/Icon'
import Input, { Textarea } from '../ui/Input'
import Select from '../ui/Select'

const TOPICS = ['בריכה', 'חד"כ', 'אחר']
const TOPIC_COLOR = { 'בריכה': 'var(--color-primary)', 'חד"כ': 'var(--color-accent-orange)', 'אחר': 'var(--color-ink-faint)' }

// Must match the default dismissal text on the backend exactly — app.py's
// action=dismiss and agent_actions.py's complaint_dismiss both default to
// this string. It's the only signal that distinguishes "dismissed" from
// "handled" (there's no stored status field, and a custom dismissal reason
// will read as "handled" here — a known, accepted limitation).
const DISMISS_DEFAULT = 'לא פנייה אמיתית — נסגר'

const GRID_COLS = '110px 110px 80px 1fr 130px 200px 96px'
const GRID_SPAN = 'col-span-7'

const STATUS_LABEL = { open: 'פתוח', assigned: 'בטיפול', handled: 'טופל', dismissed: 'נדחה' }
const STATUS_TONE = { open: 'danger', assigned: 'warning', handled: 'success', dismissed: 'neutral' }

function statusOf(c) {
  if (c.resolution) return c.resolution.trim() === DISMISS_DEFAULT ? 'dismissed' : 'handled'
  return c.assigned_date ? 'assigned' : 'open'
}

// Search normalization — same folding convention as _names_match's norm()
// in agent_actions.py, plus Hebrew-specific quote/maqaf variants a Hebrew
// keyboard actually produces (the תחום literal חד"כ uses an ASCII quote,
// but typing on a Hebrew keyboard yields the Unicode gershayim ״).
function norm(s) {
  return (s || '')
    .replace(/[״”]/g, '"')
    .replace(/[׳’]/g, "'")
    .replace(/־/g, '-')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase()
}
function digitsOnly(s) {
  return (s || '').replace(/\D/g, '')
}
function buildHaystack(c) {
  const parts = [c.customer_name, c.customer_id, c.details, c.topic, c.logged_by, c.handled_by, c.resolution].map(norm)
  parts.push(norm(c.customer_phone), digitsOnly(c.customer_phone))
  return parts.join('|')
}

function ComplaintSuggestion({ proposal, pending }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div ref={ref} className={`${GRID_SPAN} rounded-lg px-3 py-2.5`} style={{ background: SUGGESTION_BG }}>
      <div className="text-xs"><SuggestionDiff before={proposal.before} after={proposal.after} /></div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

function GhostComplaintCard({ proposal, pending }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div
      ref={ref}
      className="mb-3 rounded-xl border-[1.5px] border-dashed px-4.5 py-3.5"
      style={{ borderColor: SUGGESTION_BORDER, background: SUGGESTION_BG }}
    >
      <div className="mb-1.5 flex items-center gap-2">
        <span className="rounded-full px-2.5 py-0.5 text-2xs font-bold text-white" style={{ background: SUGGESTION_COLOR }}>
          פנייה חדשה
        </span>
      </div>
      <div className="text-sm font-semibold leading-relaxed" style={{ color: SUGGESTION_COLOR }}>
        {proposal.after}
      </div>
      <div className="mt-3">
        <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
      </div>
    </div>
  )
}

function MetaField({ label, value, title }) {
  return (
    <div title={title}>
      <div className="text-2xs font-bold uppercase tracking-wide text-ink-faint">{label}</div>
      <div className="text-xs text-ink tabular-nums">{value || '—'}</div>
    </div>
  )
}

const EDITABLE_KEYS = [
  'customer_name', 'customer_id', 'customer_phone', 'logged_by',
  'details', 'topic', 'assigned_date', 'handled_by', 'resolution', 'resolved_date',
]

function ComplaintEditPanel({ complaint, onClose, onSaved, onError }) {
  const initial = useMemo(
    () => Object.fromEntries(EDITABLE_KEYS.map((k) => [k, complaint[k] || (k === 'topic' ? 'אחר' : '')])),
    // complaint.row/month_key identify the row; re-seed the draft if the
    // row identity itself changes under this panel (shouldn't happen while
    // it's open, but guards against a stale draft if it ever does).
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [complaint.row, complaint.month_key]
  )
  const [draft, setDraft] = useState(initial)
  const [saving, setSaving] = useState(false)
  const set = (key) => (e) => setDraft((d) => ({ ...d, [key]: e.target.value }))
  const dirty = EDITABLE_KEYS.some((k) => draft[k] !== initial[k])

  async function handleSave() {
    setSaving(true)
    try {
      const changed = Object.fromEntries(EDITABLE_KEYS.filter((k) => draft[k] !== initial[k]).map((k) => [k, draft[k]]))
      if (Object.keys(changed).length > 0) {
        await updateComplaintFields(complaint.row, changed, complaint.month_key)
      }
      onSaved()
    } catch (e) {
      onError(e.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className={`${GRID_SPAN} rounded-xl border border-primary bg-surface p-4`}>
      <div className="mb-3 grid grid-cols-2 gap-x-4 gap-y-2.5 sm:grid-cols-5">
        <MetaField
          label="תאריך פנייה"
          value={complaint.date_raised}
          title="לא ניתן לעריכה — קובע את חודש הגיליון. לשינוי תאריך, שכפלו את הפנייה לתאריך אחר."
        />
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">מס&apos; לקוח</div>
          <Input size="xs" value={draft.customer_id} onChange={set('customer_id')} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">נרשם ע״י</div>
          <Input size="xs" value={draft.logged_by} onChange={set('logged_by')} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">הועבר לטיפול</div>
          <Input size="xs" placeholder="dd/mm" value={draft.assigned_date} onChange={set('assigned_date')} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">טופל ע״י</div>
          <Input size="xs" value={draft.handled_by} onChange={set('handled_by')} />
        </div>
      </div>

      <div className="mb-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">שם</div>
          <Input size="sm" value={draft.customer_name} onChange={set('customer_name')} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">טלפון</div>
          <Input size="sm" value={draft.customer_phone} onChange={set('customer_phone')} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">תחום</div>
          <Select size="sm" fullWidth value={draft.topic} onChange={set('topic')}>
            {TOPICS.map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </Select>
        </div>
      </div>

      <div className="mb-3">
        <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">פירוט</div>
        <Textarea rows={4} value={draft.details} onChange={set('details')} />
      </div>

      <div className="mb-3 grid grid-cols-2 gap-3">
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">אופן הטיפול</div>
          <Input size="sm" placeholder="ריק = פותח מחדש" value={draft.resolution} onChange={set('resolution')} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">תאריך הטיפול</div>
          <Input size="sm" placeholder="dd/mm" value={draft.resolved_date} onChange={set('resolved_date')} />
        </div>
      </div>

      <div className="flex gap-2">
        <Button variant="dark" size="sm" disabled={!dirty || saving} onClick={handleSave}>
          {saving ? 'שומר…' : 'שמור שינויים'}
        </Button>
        <Button variant="ghost" size="sm" onClick={onClose}>
          סגור
        </Button>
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
      <Button size="xs" variant="secondary" disabled={busy} onClick={() => run('assign')} title="העבר לטיפול הקבלה">
        העבר לקבלה
      </Button>
      <Button size="xs" variant="successSolid" disabled={busy} onClick={() => run('handled')} title="סמן כטופל">
        טופל
      </Button>
      <Button size="xs" variant="danger" disabled={busy} onClick={() => run('dismiss')} title="לא פנייה אמיתית">
        דחה
      </Button>
    </div>
  )
}

function RowActions({ isExpanded, onToggleEdit, onDuplicate, onDelete }) {
  return (
    <div className="flex items-center justify-end gap-1">
      <Button
        variant="ghost"
        size="xs"
        square
        icon="pencil"
        title="ערוך"
        aria-label="ערוך"
        onClick={onToggleEdit}
        className={isExpanded ? 'text-primary' : ''}
      />
      <Button variant="ghost" size="xs" square icon="copy" title="שכפל לתאריך אחר" aria-label="שכפל" onClick={onDuplicate} />
      <ConfirmButton icon="trash" label="" size="xs" title="מחק פנייה לצמיתות" onConfirm={onDelete} />
    </div>
  )
}

function ComplaintRow({ complaint: c, isExpanded, onToggleExpand, onAction, onDuplicate, onDelete, onSaved, onError, suggestion, pending }) {
  const status = c._status
  return (
    <div
      className="grid items-center gap-2 border-t border-border-subtle px-4.5 py-3 text-sm hover:bg-surface-raised"
      style={{ gridTemplateColumns: GRID_COLS }}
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
        onClick={onToggleExpand}
        className="flex min-w-0 items-center gap-1.5 truncate text-right text-ink-subtle hover:text-ink-muted"
      >
        <Icon name="chevronRight" className={`h-3 w-3 shrink-0 transition-transform duration-150 ${isExpanded ? 'rotate-90' : ''}`} />
        <span className="truncate">{c.details}</span>
      </button>
      <div>
        <Badge tone={STATUS_TONE[status]}>
          {STATUS_LABEL[status]}
          {(status === 'handled' || status === 'dismissed') && c.resolved_date ? ` (${c.resolved_date})` : ''}
        </Badge>
      </div>
      <div>
        {c.resolution ? (
          <span className="truncate text-xs text-ink-subtle" title={c.resolution}>
            {c.resolution}
          </span>
        ) : (
          <TriageActions complaint={c} onAction={onAction} />
        )}
      </div>
      <RowActions isExpanded={isExpanded} onToggleEdit={onToggleExpand} onDuplicate={onDuplicate} onDelete={onDelete} />
      {isExpanded && <ComplaintEditPanel complaint={c} onClose={onToggleExpand} onSaved={onSaved} onError={onError} />}
      {suggestion && <ComplaintSuggestion proposal={suggestion} pending={pending} />}
    </div>
  )
}

function MonthGroupHeader({ label, count }) {
  return (
    <div className="flex items-center gap-2 bg-surface px-4.5 py-2 text-2xs font-bold uppercase tracking-wide text-ink-subtle">
      {label}
      <span className="font-normal normal-case text-ink-faint">· {count}</span>
    </div>
  )
}

function DuplicateDialog({ complaint, onClose, onDone, onError }) {
  const [date, setDate] = useState(() => new Date().toISOString().slice(0, 10))
  const [saving, setSaving] = useState(false)
  const crossesMonth = date && date.slice(0, 7) !== complaint.month_key

  async function handleConfirm() {
    setSaving(true)
    try {
      const res = await createComplaint({
        customer_name: complaint.customer_name,
        customer_id: complaint.customer_id,
        customer_phone: complaint.customer_phone,
        details: complaint.details,
        topic: complaint.topic,
        date,
      })
      onDone(res)
    } catch (e) {
      onError(e.message)
      setSaving(false)
    }
  }

  return (
    <Dialog
      title="שכפול פנייה"
      description="נפתחת פנייה חדשה ופתוחה — שם, טלפון, פירוט ותחום מועתקים; מצב טיפול קודם לא מועתק."
      onCancel={onClose}
      footer={
        <>
          <Button size="md" variant="secondary" onClick={onClose}>
            ביטול
          </Button>
          <Button size="md" variant="dark" disabled={saving} onClick={handleConfirm}>
            {saving ? 'משכפל…' : 'שכפל'}
          </Button>
        </>
      }
    >
      <div className="mb-3 rounded-lg border border-border-subtle bg-surface p-3 text-xs text-ink-subtle">
        <div className="font-bold text-ink">{complaint.customer_name || '—'}</div>
        <div>
          {complaint.customer_phone || '—'} · {complaint.topic || 'אחר'}
        </div>
        <div className="mt-1 truncate">{complaint.details}</div>
      </div>
      <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">תאריך הפנייה החדשה</div>
      <Input type="date" size="sm" value={date} onChange={(e) => setDate(e.target.value)} />
      {crossesMonth && (
        <p className="m-0 mt-2 text-2xs text-ink-subtle">הפנייה תיווצר בגיליון חודש אחר — ייווצר לשונית חדשה אם אינה קיימת.</p>
      )}
    </Dialog>
  )
}

export default function Complaints() {
  const { proposal, status, error: proposalError, approve, reject, clear } = usePendingProposal()
  const [months, setMonths] = useState(null)
  const [rows, setRows] = useState(null)
  const [monthKey, setMonthKey] = useState(null)
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [expandedId, setExpandedId] = useState(null)
  const [duplicating, setDuplicating] = useState(null)
  const [error, setError] = useState(null)
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  // All months, fetched once. Search always spans every month (a deliberate
  // product decision — the agent's own search pool does the same, see
  // agent_context.complaints()), so this is the only read that makes both
  // fast: typing and switching months become pure client-side filtering
  // with zero extra requests.
  function refresh() {
    Promise.all([getComplaintMonths(), getComplaints('all')])
      .then(([monthList, allRows]) => {
        setMonths(monthList)
        setRows(allRows)
        setMonthKey((prev) => prev ?? monthList.find((m) => m.is_current)?.key ?? monthList[0]?.key ?? null)
      })
      .catch((e) => setError(e.message))
  }

  useEffect(refresh, [])

  // A proposal arriving while filtered or on another month would otherwise
  // render nothing — same rationale as KnowledgeBase.jsx's equivalent effect.
  useEffect(() => {
    const anchor = proposal?.anchor
    if (anchor?.kind !== 'complaint' && anchor?.kind !== 'complaint_new') return
    setSearch('')
    setStatusFilter('all')
    if (anchor.kind === 'complaint' && anchor.month_tab) {
      const m = months?.find((mo) => mo.tab === anchor.month_tab)
      if (m) setMonthKey(m.key)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [proposal])

  const currentTab = months?.find((m) => m.is_current)?.tab

  // Recomputed only when rows change, so typing never re-normalizes the
  // whole list on every keystroke.
  const indexed = useMemo(() => (rows || []).map((c) => ({ ...c, _status: statusOf(c), _hay: buildHaystack(c) })), [rows])

  const term = norm(search)

  const scoped = useMemo(() => (term ? indexed : indexed.filter((c) => c.month_key === monthKey)), [term, indexed, monthKey])

  const filtered = useMemo(() => {
    let out = term ? scoped.filter((c) => c._hay.includes(term)) : scoped
    if (statusFilter !== 'all') out = out.filter((c) => c._status === statusFilter)
    return out
  }, [scoped, term, statusFilter])

  const monthLabel = useMemo(() => {
    const m = new Map()
    for (const mo of months || []) m.set(mo.key, mo.hebrew_month ? `${mo.hebrew_month} ${mo.year}` : mo.tab)
    return m
  }, [months])

  // Grouped by month with headers only while searching (results can span
  // every month then); a single unlabelled group otherwise, so one render
  // path serves both.
  const groups = useMemo(() => {
    if (!term) return [{ key: monthKey, label: null, items: filtered }]
    const byMonth = new Map()
    for (const c of filtered) {
      if (!byMonth.has(c.month_key)) byMonth.set(c.month_key, [])
      byMonth.get(c.month_key).push(c)
    }
    return [...byMonth.entries()]
      .sort(([a], [b]) => (a < b ? 1 : -1))
      .map(([key, items]) => ({ key, items, label: monthLabel.get(key) || key }))
  }, [term, filtered, monthKey, monthLabel])

  // Against the unfiltered scope so the header count doesn't jitter while typing.
  const unfilteredCount = term ? indexed.length : indexed.filter((c) => c.month_key === monthKey).length
  const filtersActive = Boolean(term) || statusFilter !== 'all'

  function clearFilters() {
    setSearch('')
    setStatusFilter('all')
  }

  async function handleAction(complaint, action) {
    try {
      await updateComplaint(complaint.row, { action }, complaint.month_key)
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  async function handleDelete(complaint) {
    try {
      const expect = `${complaint.customer_name || ''}|${(complaint.details || '').slice(0, 40)}`
      await deleteComplaint(complaint.row, complaint.month_key, expect)
      // A pending proposal anchored on the deleted row now addresses
      // whatever shifted up to take its place — clear it locally rather
      // than risk it resolving against the wrong complaint.
      if (proposal?.anchor?.kind === 'complaint' && proposal.anchor.row === complaint.row && proposal.anchor.month_tab === complaint.month_tab) {
        clear()
      }
      refresh()
    } catch (e) {
      setError(e.message)
    }
  }

  function handleDuplicateDone(res) {
    setDuplicating(null)
    setSearch('')
    setMonthKey(res.month_key)
    setExpandedId(`${res.month_key}:${res.row}`)
    refresh()
  }

  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">פניות ציבור</h1>
      </div>
      <p className="m-0 mb-4 text-sm text-ink-muted">פניות שנרשמו על ידי הבוט מפניות חברים, ישירות מגיליון פניות ציבור החי.</p>

      {error && <div className="mb-3 text-sm text-danger">{error}</div>}
      {!rows && !error && <div className="text-sm text-ink-subtle">טוען פניות...</div>}

      {rows && rows.length > 0 && (
        <div className="mb-3 flex flex-col gap-2 sm:flex-row">
          <Input
            icon="search"
            size="sm"
            className="flex-1 min-w-0"
            placeholder="חיפוש בכל החודשים — שם, טלפון, ת.ז, פירוט..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Select
            size="sm"
            value={monthKey || ''}
            disabled={Boolean(term)}
            title={term ? 'החיפוש חוצה את כל החודשים' : undefined}
            onChange={(e) => setMonthKey(e.target.value)}
          >
            {(months || []).map((m) => (
              <option key={m.key} value={m.key}>
                {(m.hebrew_month ? `${m.hebrew_month} ${m.year}` : m.tab) + (m.is_current ? ' (נוכחי)' : '')}
              </option>
            ))}
          </Select>
          <Select size="sm" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="all">כל הסטטוסים</option>
            <option value="open">פתוח</option>
            <option value="assigned">בטיפול</option>
            <option value="handled">טופל</option>
            <option value="dismissed">נדחה</option>
          </Select>
        </div>
      )}

      {rows && rows.length > 0 && (
        <div className="mb-3 text-xs text-ink-subtle">
          {unfilteredCount} פניות{term ? ' בכל החודשים' : ''}
          {filtersActive && ` · ${filtered.length} מתוך ${unfilteredCount}`}
        </div>
      )}

      {proposal?.anchor?.kind === 'complaint_new' && <GhostComplaintCard proposal={proposal} pending={pending} />}

      {rows && rows.length === 0 && (
        <div className="rounded-xl border border-dashed border-border py-24 text-center">
          <Icon name="megaphone" className="mx-auto mb-3 h-8 w-8 text-ink-faint" />
          <p className="m-0 mb-1 text-sm font-bold text-ink">אין פניות ציבור עדיין</p>
          <p className="m-0 text-sm text-ink-subtle">פניות שהבוט רושם, או שנוצרות דרך הסוכן, יופיעו כאן.</p>
        </div>
      )}

      {rows && rows.length > 0 && !term && unfilteredCount === 0 && (
        <div className="rounded-xl border border-dashed border-border py-16 text-center">
          <p className="m-0 mb-1 text-sm text-ink-subtle">אין פניות בחודש זה.</p>
          <p className="m-0 text-xs text-ink-faint">נסו חודש אחר, או חפשו בכל החודשים.</p>
        </div>
      )}

      {rows && rows.length > 0 && (term || unfilteredCount > 0) && filtered.length === 0 && (
        <div className="py-16 text-center">
          <p className="m-0 mb-3 text-sm text-ink-subtle">לא נמצאו פניות תואמות.</p>
          <Button variant="ghost" size="sm" onClick={clearFilters}>
            נקה סינון
          </Button>
        </div>
      )}

      {rows && filtered.length > 0 && (
        <Card padding="none" className="overflow-hidden">
          <div
            className="grid items-center gap-2 bg-surface px-4.5 py-3 text-2xs font-bold text-ink-muted"
            style={{ gridTemplateColumns: GRID_COLS }}
          >
            <div>שם</div>
            <div>טלפון</div>
            <div>תחום</div>
            <div>פירוט</div>
            <div>סטטוס</div>
            <div>טיפול</div>
            <div />
          </div>
          {groups.map((group) => (
            <div key={group.key || 'current'}>
              {group.label && <MonthGroupHeader label={group.label} count={group.items.length} />}
              {group.items.map((c) => {
                const id = `${c.month_key}:${c.row}`
                const isExpanded = expandedId === id
                const isAnchored =
                  proposal?.anchor?.kind === 'complaint' &&
                  proposal.anchor.row === c.row &&
                  (proposal.anchor.month_tab ?? currentTab) === c.month_tab
                return (
                  <ComplaintRow
                    key={id}
                    complaint={c}
                    isExpanded={isExpanded}
                    onToggleExpand={() => setExpandedId(isExpanded ? null : id)}
                    onAction={handleAction}
                    onDuplicate={() => setDuplicating(c)}
                    onDelete={() => handleDelete(c)}
                    onSaved={() => {
                      refresh()
                      setExpandedId(null)
                    }}
                    onError={setError}
                    suggestion={isAnchored ? proposal : null}
                    pending={pending}
                  />
                )
              })}
            </div>
          ))}
        </Card>
      )}

      {duplicating && (
        <DuplicateDialog complaint={duplicating} onClose={() => setDuplicating(null)} onDone={handleDuplicateDone} onError={setError} />
      )}
    </div>
  )
}
