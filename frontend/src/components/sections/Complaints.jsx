import { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
import {
  getComplaints, getComplaintMonths, updateComplaint, updateComplaintFields,
  createComplaint, deleteComplaint, getComplaintColors, createComplaintColorRule, deleteComplaintColorRule,
  setComplaintColor, updateComplaintColorRule,
} from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import { consumeComplaintsPrefetch } from '../../complaintsPrefetch'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER, SUGGESTION_COLOR } from '../SuggestionControls'
import Alert from '../ui/Alert'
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
  return c.assigned_to ? 'assigned' : 'open'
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
  const parts = [c.customer_name, c.customer_id, c.details, c.topic, c.logged_by, c.assigned_to, c.handled_by, c.resolution].map(norm)
  parts.push(norm(c.customer_phone), digitsOnly(c.customer_phone))
  return parts.join('|')
}

// ---- Row coloring (app-side only, see complaint_colors.py — colors never
// touch the Sheet). Resolution runs client-side against rows already in
// memory: manual paint wins over any rule, and among rules the newest
// (last-created) match wins, so a later, more specific rule can override an
// older, broader one without needing to delete it first. Mirrors the order
// documented in complaint_colors.py — keep both in sync if it ever changes. ----
function conditionMatches(complaint, cond) {
  const field = norm(String(complaint[cond.field] ?? ''))
  if (cond.op === 'not_empty') return field.length > 0
  const value = norm(String(cond.value ?? ''))
  return cond.op === 'equals' ? field === value : field.includes(value)
}

// Returns {color, reason} — reason is shown as a tooltip on the row's color
// dot, since a colored row otherwise gives no way to find out why.
function resolveRowColor(complaint, colors) {
  if (!colors) return { color: null, reason: null }
  const manual = colors.manual?.[complaint.month_tab]?.[String(complaint.row)]
  if (manual) return { color: manual, reason: 'צביעה ידנית' }
  for (let i = colors.rules.length - 1; i >= 0; i--) {
    const rule = colors.rules[i]
    if (rule.conditions.every((c) => conditionMatches(complaint, c))) return { color: rule.color, reason: rule.label }
  }
  return { color: null, reason: null }
}

// Literal class-name strings, not a template interpolation — Tailwind v4's
// scanner only keeps an @theme token alive in the compiled CSS if it finds
// a matching utility class name written out literally somewhere in source.
// A dynamic `bg-row-${color}` string is invisible to that scanner and
// silently drops all eight custom properties from the build (confirmed:
// they were missing from dist/ entirely until this table existed).
const ROW_COLOR_CLASS = {
  orange: 'bg-row-orange', yellow: 'bg-row-yellow', green: 'bg-row-green', blue: 'bg-row-blue',
  red: 'bg-row-red', purple: 'bg-row-purple', pink: 'bg-row-pink', gray: 'bg-row-gray',
}
const COMPLAINT_COLORS = Object.keys(ROW_COLOR_CLASS)
const COLOR_HEBREW = {
  orange: 'כתום', yellow: 'צהוב', green: 'ירוק', blue: 'כחול',
  red: 'אדום', purple: 'סגול', pink: 'ורוד', gray: 'אפור',
}

// Must match agent_actions.py's COMPLAINT_COLOR_FIELDS exactly — both the
// manual color picker's own row-coloring and the rules manager's condition
// editor need to speak the same field set the agent uses, or a rule built
// here couldn't be understood by (or match the same rows as) one the agent
// builds from a chat request.
const COMPLAINT_COLOR_FIELDS = ['customer_name', 'customer_id', 'customer_phone', 'topic', 'details', 'resolution', 'assigned_to', 'handled_by']
const FIELD_LABEL = {
  customer_name: 'שם לקוח', customer_id: "מס' לקוח", customer_phone: 'טלפון', topic: 'תחום',
  details: 'פירוט', resolution: 'אופן טיפול', assigned_to: 'הועבר לטיפול', handled_by: 'טופל ע"י',
}
const COMPLAINT_COLOR_OPS = ['contains', 'equals', 'not_empty']
const OP_LABEL = { contains: 'מכיל', equals: 'שווה בדיוק', not_empty: 'לא ריק' }

function conditionLabel(c) {
  const field = FIELD_LABEL[c.field] || c.field
  return c.op === 'not_empty' ? `${field} לא ריק` : `${field} ${OP_LABEL[c.op]} "${c.value}"`
}

// Shared by CreateDialog, ComplaintEditPanel, and RuleEditForm — a row of
// swatches (plus an optional "none" circle) rather than a <Select>, so
// picking a color reads the same way it looks once applied to a row.
function ColorSwatchPicker({ value, onChange, allowNone = true }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {allowNone && (
        <button
          type="button"
          onClick={() => onChange('')}
          title="ללא צבע"
          className={`flex h-6 w-6 items-center justify-center rounded-full border-2 bg-surface-raised ${!value ? 'border-primary' : 'border-border'}`}
        >
          <Icon name="close" className="h-3 w-3 text-ink-faint" />
        </button>
      )}
      {COMPLAINT_COLORS.map((c) => (
        <button
          key={c}
          type="button"
          onClick={() => onChange(c)}
          title={COLOR_HEBREW[c]}
          className={`h-6 w-6 rounded-full border-2 ${ROW_COLOR_CLASS[c]} ${value === c ? 'border-primary' : 'border-transparent'}`}
        />
      ))}
    </div>
  )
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

// Row coloring proposals (complaint_color_rows / _rule / _clear) never
// target one specific row — they can affect several, or none yet (a
// standing rule). Same shared-banner shape as GhostComplaintCard above,
// generic over the three kinds since the backend's preview() already
// renders a complete Hebrew sentence — this just needs a badge + the
// approve/reject controls every proposal needs regardless of anchor kind.
const COLOR_ANCHOR_KINDS = ['complaint_color_rows', 'complaint_color_rule', 'complaint_color_clear']
const COLOR_ANCHOR_LABEL = {
  complaint_color_rows: 'צביעת פניות',
  complaint_color_rule: 'כלל צביעה',
  complaint_color_clear: 'הסרת צביעה',
}

function ColorActionBanner({ proposal, pending }) {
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
          {COLOR_ANCHOR_LABEL[proposal.anchor?.kind] || 'צביעת פניות'}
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

// Standing color rules are otherwise invisible state — a row is colored and
// there's no on-screen way to find out why, or to kill the rule without
// phrasing a request back to the agent. This makes every active rule a
// small removable chip. Reuses ROW_COLOR_CLASS (defined below, module
// scope) rather than a dynamic `bg-row-${color}` string for the same
// Tailwind-tree-shaking reason noted there.
function ColorRulesStrip({ rules, onEdit, onCreate, onRemoved, onError }) {
  const [removingId, setRemovingId] = useState(null)

  async function handleRemove(rule) {
    setRemovingId(rule.id)
    try {
      await deleteComplaintColorRule(rule.id)
      onRemoved()
    } catch (e) {
      onError(e.message)
      setRemovingId(null)
    }
  }

  return (
    <div className="mb-3 flex flex-wrap items-center gap-1.5">
      {(rules || []).map((rule) => (
        <span
          key={rule.id}
          className={`${ROW_COLOR_CLASS[rule.color] || ''} inline-flex items-center gap-1.5 rounded-full border border-border-subtle px-2.5 py-1 text-2xs font-semibold text-ink`}
        >
          <button type="button" onClick={() => onEdit(rule.id)} className="hover:underline" title="ערוך כלל צביעה">
            {rule.label}
          </button>
          <button
            type="button"
            disabled={removingId === rule.id}
            onClick={() => handleRemove(rule)}
            className="text-ink-faint hover:text-danger disabled:opacity-40"
            title="בטל כלל צביעה"
          >
            <Icon name="close" className="h-2.5 w-2.5" />
          </button>
        </span>
      ))}
      <button
        type="button"
        onClick={onCreate}
        className="inline-flex items-center gap-1 rounded-full border border-dashed border-border px-2.5 py-1 text-2xs font-semibold text-ink-subtle hover:border-primary hover:text-primary"
      >
        <Icon name="plus" className="h-2.5 w-2.5" />
        כלל חדש
      </button>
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
  'details', 'topic', 'assigned_to', 'handled_by', 'resolution', 'resolved_date',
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
  const initialColor = complaint._color || ''
  const [colorDraft, setColorDraft] = useState(initialColor)
  const [saving, setSaving] = useState(false)
  const set = (key) => (e) => setDraft((d) => ({ ...d, [key]: e.target.value }))
  const dirty = EDITABLE_KEYS.some((k) => draft[k] !== initial[k]) || colorDraft !== initialColor

  async function handleSave() {
    setSaving(true)
    try {
      const changed = Object.fromEntries(EDITABLE_KEYS.filter((k) => draft[k] !== initial[k]).map((k) => [k, draft[k]]))
      if (Object.keys(changed).length > 0) {
        await updateComplaintFields(complaint.row, changed, complaint.month_key)
      }
      if (colorDraft !== initialColor) {
        await setComplaintColor(complaint.month_tab, complaint.row, colorDraft)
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
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">הועבר לטיפול האחראי</div>
          <Input size="xs" placeholder="שם האחראי" value={draft.assigned_to} onChange={set('assigned_to')} />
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

      <div className="mb-3">
        <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">צבע</div>
        <ColorSwatchPicker value={colorDraft} onChange={setColorDraft} />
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

// Actions are hidden until the row is hovered or one of them holds keyboard
// focus (focus-within, not just hover — a hover-only reveal would make them
// keyboard-unreachable, see ui-guidelines "Hover vs Tap"). Forced visible
// while the row's own edit panel is open, since the user is mid-action on it.
function RowActions({ isExpanded, isResolved, onToggleEdit, onDuplicate, onReopen, onDelete }) {
  return (
    <div
      className={`flex items-center justify-end gap-1 transition-opacity duration-150 group-hover:opacity-100 focus-within:opacity-100 ${isExpanded ? 'opacity-100' : 'opacity-0'}`}
    >
      {isResolved && (
        <ConfirmButton
          variant="secondary"
          icon="refresh"
          label=""
          size="xs"
          title="פתח מחדש"
          confirmLabel="לפתוח מחדש?"
          onConfirm={onReopen}
        />
      )}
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

function ComplaintRow({ complaint: c, isExpanded, onToggleExpand, onAction, onDuplicate, onDelete, onReopen, onSaved, onError, suggestion, pending }) {
  const status = c._status
  return (
    <div
      className={`group grid items-center gap-2 border-t border-border-subtle px-4.5 py-3 text-sm ${c._color ? ROW_COLOR_CLASS[c._color] : 'hover:bg-surface-raised'}`}
      style={{ gridTemplateColumns: GRID_COLS }}
    >
      <div className="flex min-w-0 items-center gap-1.5 font-semibold">
        {c._color && (
          <span
            className={`h-2.5 w-2.5 shrink-0 rounded-full border border-border-subtle ${ROW_COLOR_CLASS[c._color] || ''}`}
            title={c._colorReason || undefined}
          />
        )}
        <span className="truncate">{c.customer_name || '—'}</span>
      </div>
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
      <RowActions
        isExpanded={isExpanded}
        isResolved={Boolean(c.resolution)}
        onToggleEdit={onToggleExpand}
        onDuplicate={onDuplicate}
        onReopen={onReopen}
        onDelete={onDelete}
      />
      {isExpanded && <ComplaintEditPanel complaint={c} onClose={onToggleExpand} onSaved={onSaved} onError={onError} />}
      {suggestion && <ComplaintSuggestion proposal={suggestion} pending={pending} />}
    </div>
  )
}

const STATUS_FILTER_OPTIONS = [
  { key: 'all', label: 'הכל' },
  { key: 'open', label: STATUS_LABEL.open },
  { key: 'assigned', label: STATUS_LABEL.assigned },
  { key: 'handled', label: STATUS_LABEL.handled },
  { key: 'dismissed', label: STATUS_LABEL.dismissed },
]

// Replaces the old status <Select> — current workload should be legible on
// arrival at a reception desk, not hidden behind a dropdown.
function StatusFilterTiles({ counts, active, onChange }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {STATUS_FILTER_OPTIONS.map((opt) => (
        <button
          key={opt.key}
          type="button"
          onClick={() => onChange(opt.key)}
          className={`flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors ${
            active === opt.key
              ? 'border-primary bg-primary-subtle text-primary'
              : 'border-border-subtle bg-surface-raised text-ink-subtle hover:border-border hover:text-ink'
          }`}
        >
          {opt.label}
          <span className="tabular-nums">{counts[opt.key] || 0}</span>
        </button>
      ))}
    </div>
  )
}

// Loading placeholder for both the first paint and a month switch that
// hasn't backfilled yet — replaces two different bare-text states with one
// shape that matches the real table, so nothing jumps when data lands.
function SkeletonRow() {
  return (
    <div className="grid items-center gap-2 border-t border-border-subtle px-4.5 py-3" style={{ gridTemplateColumns: GRID_COLS }}>
      {Array.from({ length: 7 }).map((_, i) => (
        <div key={i} className="h-3.5 animate-pulse rounded bg-surface-sunken" />
      ))}
    </div>
  )
}

function ComplaintsSkeleton() {
  return (
    <Card padding="none" className="overflow-hidden">
      <div className="grid items-center gap-2 bg-surface px-4.5 py-3" style={{ gridTemplateColumns: GRID_COLS }}>
        {Array.from({ length: 7 }).map((_, i) => (
          <div key={i} className="h-2.5 w-10 animate-pulse rounded bg-surface-sunken" />
        ))}
      </div>
      {Array.from({ length: 6 }).map((_, i) => (
        <SkeletonRow key={i} />
      ))}
    </Card>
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

function CreateDialog({ monthKey, onClose, onDone, onError }) {
  const [year, month] = monthKey.split('-').map(Number)
  const monthStart = `${monthKey}-01`
  const monthEnd = new Date(year, month, 0).toISOString().slice(0, 10)
  const today = new Date().toISOString().slice(0, 10)

  const [date, setDate] = useState(today >= monthStart && today <= monthEnd ? today : monthStart)
  const [name, setName] = useState('')
  const [customerId, setCustomerId] = useState('')
  const [phone, setPhone] = useState('')
  const [topic, setTopic] = useState('אחר')
  const [assignedTo, setAssignedTo] = useState('')
  const [color, setColor] = useState('')
  const [details, setDetails] = useState('')
  const [saving, setSaving] = useState(false)
  const valid = name.trim() && details.trim()

  async function handleConfirm() {
    if (!valid) return
    setSaving(true)
    try {
      const res = await createComplaint({
        customer_name: name.trim(),
        customer_id: customerId.trim(),
        customer_phone: phone.trim(),
        details: details.trim(),
        topic,
        date,
        logged_by: 'קבלה',
        assigned_to: assignedTo.trim(),
      })
      if (color) {
        // The complaint itself is already created at this point — a failed
        // color write shouldn't read as "creation failed", so it's reported
        // but doesn't block onDone.
        try {
          await setComplaintColor(res.month_tab, res.row, color)
        } catch (e) {
          onError(`הפנייה נוצרה, אך הצביעה נכשלה: ${e.message}`)
        }
      }
      onDone(res)
    } catch (e) {
      onError(e.message)
      setSaving(false)
    }
  }

  return (
    <Dialog
      title="פנייה חדשה"
      description="רישום ידני של פנייה — נפתחת כפנייה חדשה ופתוחה, בחודש הנוכחי."
      onCancel={onClose}
      footer={
        <>
          <Button size="md" variant="secondary" onClick={onClose}>
            ביטול
          </Button>
          <Button size="md" variant="dark" disabled={saving || !valid} onClick={handleConfirm}>
            {saving ? 'יוצר…' : 'צור פנייה'}
          </Button>
        </>
      }
    >
      <div className="mb-3 grid grid-cols-2 gap-3">
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">שם *</div>
          <Input size="sm" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">טלפון</div>
          <Input size="sm" value={phone} onChange={(e) => setPhone(e.target.value)} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">מס&apos; לקוח</div>
          <Input size="sm" value={customerId} onChange={(e) => setCustomerId(e.target.value)} />
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">תחום</div>
          <Select size="sm" fullWidth value={topic} onChange={(e) => setTopic(e.target.value)}>
            {TOPICS.map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </Select>
        </div>
        <div>
          <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">הועבר לטיפול האחראי</div>
          <Input size="sm" placeholder="שם האחראי (לא חובה)" value={assignedTo} onChange={(e) => setAssignedTo(e.target.value)} />
        </div>
      </div>
      <div className="mb-3">
        <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">צבע (לא חובה)</div>
        <ColorSwatchPicker value={color} onChange={setColor} />
      </div>
      <div className="mb-3">
        <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">פירוט *</div>
        <Textarea rows={3} value={details} onChange={(e) => setDetails(e.target.value)} />
      </div>
      <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">תאריך הפנייה</div>
      <Input type="date" size="sm" min={monthStart} max={monthEnd} value={date} onChange={(e) => setDate(e.target.value)} />
    </Dialog>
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

// Up to 2 conditions in the UI — matches what the agent itself can build
// (agent_actions.py's flat field/field2 schema), so a rule edited here and
// one built from a chat request stay in the same shape.
const MAX_RULE_CONDITIONS = 2
const EMPTY_CONDITION = { field: 'topic', op: 'contains', value: '' }

function RuleEditForm({ rule, saving, onSave, onCancel }) {
  const [color, setColor] = useState(rule.color)
  const [label, setLabel] = useState(rule.label)
  const [conditions, setConditions] = useState(rule.conditions.length ? rule.conditions.map((c) => ({ ...c })) : [{ ...EMPTY_CONDITION }])

  function updateCondition(i, patch) {
    setConditions((cs) => cs.map((c, idx) => (idx === i ? { ...c, ...patch } : c)))
  }

  const valid = label.trim() && conditions.every((c) => c.op === 'not_empty' || c.value.trim())

  function handleSave() {
    if (!valid) return
    onSave({
      color,
      label: label.trim(),
      conditions: conditions.map((c) => ({ ...c, value: c.op === 'not_empty' ? '' : c.value.trim() })),
    })
  }

  return (
    <div>
      <div className="mb-3">
        <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">צבע</div>
        <ColorSwatchPicker value={color} onChange={setColor} allowNone={false} />
      </div>
      <div className="mb-3">
        <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">שם הכלל</div>
        <Input size="sm" value={label} onChange={(e) => setLabel(e.target.value)} />
      </div>
      {conditions.map((c, i) => (
        <div key={i} className="mb-2 flex items-end gap-1.5">
          <div className="flex-1">
            <div className="mb-1 text-2xs font-bold text-ink-faint">שדה</div>
            <Select size="xs" fullWidth value={c.field} onChange={(e) => updateCondition(i, { field: e.target.value })}>
              {COMPLAINT_COLOR_FIELDS.map((f) => (
                <option key={f} value={f}>{FIELD_LABEL[f]}</option>
              ))}
            </Select>
          </div>
          <div className="flex-1">
            <div className="mb-1 text-2xs font-bold text-ink-faint">התאמה</div>
            <Select size="xs" fullWidth value={c.op} onChange={(e) => updateCondition(i, { op: e.target.value })}>
              {COMPLAINT_COLOR_OPS.map((o) => (
                <option key={o} value={o}>{OP_LABEL[o]}</option>
              ))}
            </Select>
          </div>
          {c.op !== 'not_empty' && (
            <div className="flex-1">
              <div className="mb-1 text-2xs font-bold text-ink-faint">ערך</div>
              <Input size="xs" value={c.value} onChange={(e) => updateCondition(i, { value: e.target.value })} />
            </div>
          )}
          {conditions.length > 1 && (
            <Button size="xs" variant="ghost" square onClick={() => setConditions((cs) => cs.filter((_, idx) => idx !== i))}>
              <Icon name="close" className="h-3 w-3" />
            </Button>
          )}
        </div>
      ))}
      {conditions.length < MAX_RULE_CONDITIONS && (
        <Button size="xs" variant="dashed" icon="plus" onClick={() => setConditions((cs) => [...cs, { ...EMPTY_CONDITION }])}>
          הוסף תנאי
        </Button>
      )}
      <div className="mt-4 flex justify-end gap-2">
        <Button size="md" variant="secondary" onClick={onCancel}>
          ביטול
        </Button>
        <Button size="md" variant="dark" disabled={saving || !valid} onClick={handleSave}>
          {saving ? 'שומר…' : 'שמור'}
        </Button>
      </div>
    </div>
  )
}

function RulesManagerDialog({ rules, initialMode = 'list', initialRuleId = null, onClose, onChanged, onError }) {
  const [mode, setMode] = useState(initialMode)
  const [editingId, setEditingId] = useState(initialRuleId)
  const [saving, setSaving] = useState(false)
  const [deletingId, setDeletingId] = useState(null)
  const editingRule = rules.find((r) => r.id === editingId)
  const showForm = mode === 'edit' || mode === 'create'

  async function handleDelete(rule) {
    setDeletingId(rule.id)
    try {
      await deleteComplaintColorRule(rule.id)
      onChanged()
    } catch (e) {
      onError(e.message)
    } finally {
      setDeletingId(null)
    }
  }

  async function handleSaveEdit(patch) {
    setSaving(true)
    try {
      await updateComplaintColorRule(editingId, patch)
      setMode('list')
      onChanged()
    } catch (e) {
      onError(e.message)
    } finally {
      setSaving(false)
    }
  }

  async function handleCreate(patch) {
    setSaving(true)
    try {
      await createComplaintColorRule(patch)
      setMode('list')
      onChanged()
    } catch (e) {
      onError(e.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog
      title={mode === 'create' ? 'כלל צביעה חדש' : mode === 'edit' ? 'עריכת כלל צביעה' : 'כללי צביעה פעילים'}
      onCancel={showForm ? () => setMode('list') : onClose}
      footer={showForm ? <></> : <Button size="md" variant="secondary" onClick={onClose}>סגור</Button>}
    >
      {mode === 'create' ? (
        <RuleEditForm
          rule={{ color: 'blue', label: '', conditions: [{ ...EMPTY_CONDITION }] }}
          saving={saving}
          onSave={handleCreate}
          onCancel={() => setMode('list')}
        />
      ) : mode === 'edit' && editingRule ? (
        <RuleEditForm rule={editingRule} saving={saving} onSave={handleSaveEdit} onCancel={() => setMode('list')} />
      ) : rules.length === 0 ? (
        <div>
          <p className="m-0 mb-3 text-sm text-ink-subtle">אין כללי צביעה פעילים כרגע.</p>
          <Button size="sm" variant="dashed" icon="plus" onClick={() => setMode('create')}>
            כלל חדש
          </Button>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {rules.map((rule) => (
            <div key={rule.id} className="flex items-center gap-2 rounded-lg border border-border-subtle p-2.5">
              <span className={`h-4 w-4 shrink-0 rounded-full ${ROW_COLOR_CLASS[rule.color] || ''}`} />
              <div className="min-w-0 flex-1">
                <div className="truncate text-sm font-semibold text-ink">{rule.label}</div>
                <div className="truncate text-2xs text-ink-subtle">{rule.conditions.map(conditionLabel).join(' וגם ')}</div>
              </div>
              <Button
                size="xs"
                variant="ghost"
                square
                title="ערוך"
                onClick={() => {
                  setEditingId(rule.id)
                  setMode('edit')
                }}
              >
                <Icon name="pencil" className="h-3.5 w-3.5" />
              </Button>
              <ConfirmButton
                icon="trash"
                label=""
                size="xs"
                title="מחק כלל"
                disabled={deletingId === rule.id}
                onConfirm={() => handleDelete(rule)}
              />
            </div>
          ))}
          <Button size="sm" variant="dashed" icon="plus" className="mt-1" onClick={() => setMode('create')}>
            כלל חדש
          </Button>
        </div>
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
  const [creating, setCreating] = useState(false)
  const [rulesDialog, setRulesDialog] = useState(null) // null | { mode: 'list'|'edit'|'create', ruleId? }
  const [error, setError] = useState(null)
  const [yearLoaded, setYearLoaded] = useState(false)
  const [colors, setColors] = useState(null)
  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  // Search always spans every visible month (a deliberate product decision
  // — the agent's own search pool does the same, see agent_context.complaints()),
  // and the year is now server-side scoped to ~hundreds of rows (not the old
  // 7,382 across 5 years — see sheets_write._is_tab_visible), so a normal
  // refresh just re-reads everything visible in one call. Colors come along
  // for the ride — a local JSON read, effectively free next to a Sheets call.
  function refresh() {
    Promise.all([getComplaintMonths(), getComplaints('all'), getComplaintColors()])
      .then(([monthList, allRows, colorData]) => {
        setMonths(monthList)
        setRows(allRows)
        setColors(colorData)
        setYearLoaded(true)
        setMonthKey((prev) => prev ?? monthList.find((m) => m.is_current)?.key ?? monthList[0]?.key ?? null)
      })
      .catch((e) => setError(e.message))
  }

  // First paint only: the current month is what staff actually use, so it
  // renders instantly instead of waiting on the whole year. The rest of the
  // visible year backfills right after, quietly — cross-month search and
  // other-month browsing just work a beat later, with a spinner (see
  // monthDataReady below) if you switch months before it lands.
  useEffect(() => {
    // Dashboard kicks this same fetch off the moment the app opens (see
    // complaintsPrefetch.js) — reuse it if it's already in flight or done,
    // so a click into this tab shortly after boot pays none of the network
    // wait. A later remount (revisiting the tab) has nothing to consume and
    // falls through to a fresh fetch, same as before.
    ;(consumeComplaintsPrefetch() || Promise.all([getComplaintMonths(), getComplaints('month'), getComplaintColors()]))
      .then(([monthList, currentRows, colorData]) => {
        setMonths(monthList)
        setRows(currentRows)
        setColors(colorData)
        setMonthKey((prev) => prev ?? monthList.find((m) => m.is_current)?.key ?? monthList[0]?.key ?? null)
        return getComplaints('all').then((allRows) => {
          setRows(allRows)
          setYearLoaded(true)
        })
      })
      .catch((e) => setError(e.message))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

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
  const currentMonthKey = months?.find((m) => m.is_current)?.key

  // Right after mount, `rows` only holds the current month (see the load
  // effect above). Any other month reads as genuinely empty until the
  // background fetch lands — this tells the UI the difference, so it shows
  // a spinner instead of a false "no complaints this month".
  const monthDataReady = yearLoaded || monthKey === currentMonthKey

  // Recomputed only when rows or colors change, so typing never re-normalizes
  // the whole list on every keystroke.
  const indexed = useMemo(
    () =>
      (rows || []).map((c) => {
        const { color, reason } = resolveRowColor(c, colors)
        return { ...c, _status: statusOf(c), _hay: buildHaystack(c), _color: color, _colorReason: reason }
      }),
    [rows, colors]
  )

  // 7000+ complaints across all months, unvirtualized rows — a broad Hebrew
  // term (matches most of the Hebrew-only dataset) can select thousands of
  // rows, and re-rendering that synchronously on every keystroke blocked the
  // input's own repaint, so typing itself looked stuck. English terms rarely
  // match anything in an all-Hebrew dataset, so the same lag never showed —
  // it was never about the language, just how much it happened to match.
  // Deferring the derived term keeps `search` (and the input's displayed
  // value) updating immediately every keystroke; the expensive filter/group
  // recompute runs after, at lower priority.
  const deferredSearch = useDeferredValue(search)
  const term = norm(deferredSearch)

  const scoped = useMemo(() => (term ? indexed : indexed.filter((c) => c.month_key === monthKey)), [term, indexed, monthKey])

  // Split from the status filter so stat-tile counts reflect the search
  // scope regardless of which tile is active — clicking "טופל" shouldn't
  // change what "פתוח"'s own count reads.
  const searchFiltered = useMemo(() => (term ? scoped.filter((c) => c._hay.includes(term)) : scoped), [scoped, term])

  const filtered = useMemo(
    () => (statusFilter !== 'all' ? searchFiltered.filter((c) => c._status === statusFilter) : searchFiltered),
    [searchFiltered, statusFilter]
  )

  const statusCounts = useMemo(() => {
    const counts = { all: searchFiltered.length, open: 0, assigned: 0, handled: 0, dismissed: 0 }
    for (const c of searchFiltered) counts[c._status] = (counts[c._status] || 0) + 1
    return counts
  }, [searchFiltered])

  const monthLabel = useMemo(() => {
    const m = new Map()
    for (const mo of months || []) m.set(mo.key, mo.hebrew_month ? `${mo.hebrew_month} ${mo.year}` : mo.tab)
    return m
  }, [months])

  // Newest complaint first, always. The Sheet is append-ordered, so its own
  // row order is oldest-first — reading it straight through puts the newest
  // entry at the bottom of the table. `row` is the real 1-indexed sheet row
  // (sheets_write._rows_to_records), so descending row == newest first, and
  // it stays deterministic where a date field would tie or be blank. Copy
  // before sorting: when statusFilter is 'all', `filtered` is the same array
  // reference as `searchFiltered`, which statusCounts also reads.
  const byNewest = (items) => [...items].sort((a, b) => b.row - a.row)

  // Grouped by month with headers only while searching (results can span
  // every month then); a single unlabelled group otherwise, so one render
  // path serves both. Month groups are newest-month-first for the same reason.
  const groups = useMemo(() => {
    if (!term) return [{ key: monthKey, label: null, items: byNewest(filtered) }]
    const byMonth = new Map()
    for (const c of filtered) {
      if (!byMonth.has(c.month_key)) byMonth.set(c.month_key, [])
      byMonth.get(c.month_key).push(c)
    }
    return [...byMonth.entries()]
      .sort(([a], [b]) => (a < b ? 1 : -1))
      .map(([key, items]) => ({ key, items: byNewest(items), label: monthLabel.get(key) || key }))
  }, [term, filtered, monthKey, monthLabel])

  const unfilteredCount = scoped.length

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

  async function handleReopen(complaint) {
    try {
      await updateComplaintFields(complaint.row, { resolution: '', resolved_date: '' }, complaint.month_key)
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

  function handleCreateDone(res) {
    setCreating(false)
    setSearch('')
    setMonthKey(res.month_key)
    setExpandedId(`${res.month_key}:${res.row}`)
    refresh()
  }

  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <h1 className="m-0 text-2xl font-extrabold">פניות ציבור</h1>
        {currentMonthKey && (
          <Button size="sm" variant="primary" icon="plus" onClick={() => setCreating(true)}>
            פנייה חדשה
          </Button>
        )}
      </div>
      <p className="m-0 mb-4 text-sm text-ink-muted">פניות שנרשמו על ידי הבוט מפניות חברים, ישירות מגיליון פניות ציבור החי.</p>

      <ColorRulesStrip
        rules={colors?.rules}
        onEdit={(ruleId) => setRulesDialog({ mode: 'edit', ruleId })}
        onCreate={() => setRulesDialog({ mode: 'create' })}
        onRemoved={refresh}
        onError={setError}
      />

      {error && (
        <Alert tone="danger" onDismiss={() => setError(null)} className="mb-3">
          {error}
        </Alert>
      )}
      {!rows && !error && <ComplaintsSkeleton />}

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
          <Button size="sm" variant="secondary" icon="tag" onClick={() => setRulesDialog({ mode: 'list' })}>
            כללי צביעה
          </Button>
        </div>
      )}

      {rows && rows.length > 0 && (monthDataReady || term) && (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <StatusFilterTiles counts={statusCounts} active={statusFilter} onChange={setStatusFilter} />
          {term && <span className="text-2xs text-ink-faint">החיפוש חוצה את כל החודשים</span>}
        </div>
      )}

      {proposal?.anchor?.kind === 'complaint_new' && <GhostComplaintCard proposal={proposal} pending={pending} />}
      {COLOR_ANCHOR_KINDS.includes(proposal?.anchor?.kind) && <ColorActionBanner proposal={proposal} pending={pending} />}

      {rows && rows.length === 0 && (
        <div className="rounded-xl border border-dashed border-border py-24 text-center">
          <Icon name="megaphone" className="mx-auto mb-3 h-8 w-8 text-ink-faint" />
          <p className="m-0 mb-1 text-sm font-bold text-ink">אין פניות ציבור עדיין</p>
          <p className="m-0 mb-4 text-sm text-ink-subtle">פניות שהבוט רושם, או שנוצרות דרך הסוכן, יופיעו כאן.</p>
          {currentMonthKey && (
            <Button size="sm" variant="dark" icon="plus" onClick={() => setCreating(true)}>
              פנייה חדשה
            </Button>
          )}
        </div>
      )}

      {rows && !term && !monthDataReady && <ComplaintsSkeleton />}

      {rows && rows.length > 0 && !term && monthDataReady && unfilteredCount === 0 && (
        <div className="rounded-xl border border-dashed border-border py-24 text-center">
          <Icon name="calendar" className="mx-auto mb-3 h-8 w-8 text-ink-faint" />
          <p className="m-0 mb-1 text-sm font-bold text-ink">אין פניות בחודש זה</p>
          <p className="m-0 text-sm text-ink-subtle">נסו חודש אחר, או חפשו בכל החודשים.</p>
        </div>
      )}

      {rows && rows.length > 0 && (term || unfilteredCount > 0) && filtered.length === 0 && (
        <div className="rounded-xl border border-dashed border-border py-16 text-center">
          <Icon name="search" className="mx-auto mb-3 h-8 w-8 text-ink-faint" />
          <p className="m-0 mb-1 text-sm font-bold text-ink">לא נמצאו פניות תואמות</p>
          <p className="m-0 mb-4 text-sm text-ink-subtle">נסו לשנות את החיפוש או הסינון.</p>
          <Button variant="ghost" size="sm" onClick={clearFilters}>
            נקה סינון
          </Button>
        </div>
      )}

      {rows && filtered.length > 0 && (
        <Card padding="none" className="overflow-x-auto">
          <div style={{ minWidth: '960px' }}>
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
                      onReopen={() => handleReopen(c)}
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
          </div>
        </Card>
      )}

      {duplicating && (
        <DuplicateDialog complaint={duplicating} onClose={() => setDuplicating(null)} onDone={handleDuplicateDone} onError={setError} />
      )}

      {creating && currentMonthKey && (
        <CreateDialog monthKey={currentMonthKey} onClose={() => setCreating(false)} onDone={handleCreateDone} onError={setError} />
      )}

      {rulesDialog && (
        <RulesManagerDialog
          rules={colors?.rules || []}
          initialMode={rulesDialog.mode}
          initialRuleId={rulesDialog.ruleId}
          onClose={() => setRulesDialog(null)}
          onChanged={refresh}
          onError={setError}
        />
      )}
    </div>
  )
}
