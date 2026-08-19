import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { getKb, saveKb } from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER, SUGGESTION_COLOR } from '../SuggestionControls'
import { useSortable } from '../../useSortable'
import Badge from '../ui/Badge'
import Button from '../ui/Button'
import ConfirmButton from '../ui/ConfirmButton'
import Icon from '../ui/Icon'
import Input, { Textarea } from '../ui/Input'

// Most kb.json topic titles already carry an emoji (בריכה 🏊, מגרשי טניס 🎾…);
// two don't. Frontend-only fill-in so all six tabs read consistently — the
// title itself, and what kb_render.py writes into the bot's .txt files,
// stays byte-identical either way.
const EMOJI = /[\p{Extended_Pictographic}️‍]/u
const FALLBACK_EMOJI = {
  'מתקנים_כלליים.txt': '🏢',
  'פרטי_קשר.txt': '📞',
}
function displayTitle(title, file) {
  if (EMOJI.test(title)) return title
  const emoji = FALLBACK_EMOJI[file]
  return emoji ? `${title} ${emoji}` : title
}

function itemText(item) {
  if (item.type === 'hours') return `${item.label} ${item.value}`
  if (item.type === 'price') return `${item.label} ${item.price} ${item.discounted ?? ''}`
  if (item.type === 'tiered_price') {
    return `${item.label} ${item.base} ${item.unit_price} ${item.unit_label_singular} ${item.unit_label_plural}`
  }
  return item.text
}

// Section header matches surface every item in the section (searching
// "מחירון" should return the whole pricing block, not just rows that
// happen to contain that word); otherwise each item is checked on its own.
function sectionEntries(section, term) {
  const headerMatches = term && (section.headers || []).join(' ').includes(term)
  return section.items
    .map((item, itemIdx) => ({ item, itemIdx }))
    .filter(({ item }) => !term || headerMatches || itemText(item).includes(term))
}

const NEW_ITEM_TYPES = [
  { type: 'text', label: 'שורת מידע', build: () => ({ type: 'text', text: '' }) },
  { type: 'hours', label: 'שעות', build: () => ({ type: 'hours', label: '', value: '' }) },
  { type: 'price', label: 'מחיר', build: () => ({ type: 'price', label: '', price: '' }) },
  {
    type: 'tiered_price',
    label: 'מחיר מדורג',
    build: () => ({
      type: 'tiered_price',
      label: '',
      base: '',
      unit_price: '',
      unit_label_singular: '',
      unit_label_plural: '',
      min_units: 1,
      max_units: 5,
    }),
  },
]

function ItemSuggestion({ suggestion }) {
  const ref = useRef(null)
  useEffect(() => {
    scrollToAnchor(ref.current)
    // Only re-scroll when a new suggestion actually appears — the object
    // itself is recreated every render, so key off its presence, not identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [Boolean(suggestion)])

  return (
    <div ref={ref} className="rounded-lg px-2.5 py-2" style={{ background: SUGGESTION_BG }}>
      <div className="text-xs"><SuggestionDiff before={suggestion.before} after={suggestion.after} /></div>
      <SuggestionControls
        warnings={suggestion.warnings}
        destructive={suggestion.destructive}
        status={suggestion.status}
        error={suggestion.error}
        onApprove={suggestion.onApprove}
        onReject={suggestion.onReject}
      />
    </div>
  )
}

// `drag`, when present, is { ref, onPointerDown, style, disabled } from
// useSortable's dragProps() — spread directly onto the card's own root
// element. There's no dedicated handle: a pointerdown anywhere on the
// card's background starts the drag, and useSortable itself lets a
// pointerdown on an input/textarea/button pass through untouched. There
// are no drop-target handlers either — the target slot is computed from
// pointer geometry.
function ItemEditor({ item, onChange, onDelete, deleteDisabled, suggestion, dirty, autoFocus, drag }) {
  let row
  if (item.type === 'hours') {
    row = (
      <div className="flex min-w-0 items-center gap-2 py-2 text-sm">
        <input
          autoFocus={autoFocus}
          placeholder="לדוגמה: יום ג'"
          className="w-32 shrink-0 rounded-lg border border-border px-2 py-1 text-ink-subtle"
          value={item.label}
          onChange={(e) => onChange({ ...item, label: e.target.value })}
        />
        <span className="text-ink-subtle">:</span>
        <input
          placeholder="06:00-22:00"
          className="min-w-0 flex-1 rounded-lg border border-border px-2 py-1 font-bold text-ink tabular-nums"
          value={item.value}
          onChange={(e) => onChange({ ...item, value: e.target.value })}
        />
      </div>
    )
  } else if (item.type === 'price') {
    row = (
      <div className="flex min-w-0 items-center gap-2 py-2 text-sm">
        <input
          autoFocus={autoFocus}
          placeholder="שם הפריט"
          className="min-w-0 flex-1 rounded-lg border border-border px-2 py-1 text-ink-subtle"
          value={item.label}
          onChange={(e) => onChange({ ...item, label: e.target.value })}
        />
        <input
          placeholder="0"
          className="w-16 rounded-lg border border-border px-2 py-1 text-center font-bold text-ink tabular-nums"
          value={item.price}
          onChange={(e) => {
            const price = e.target.value
            // Once a discount exists on this row, it's pegged to the regular
            // price (10% off, rounded up) — no separate manual sync step.
            const discounted =
              item.discounted !== undefined ? String(Math.ceil((Number(price) || 0) * 0.9)) : item.discounted
            onChange({ ...item, price, discounted })
          }}
        />
        <span className="text-2xs text-ink-subtle">₪</span>
        {item.discounted !== undefined ? (
          <>
            <span className="text-2xs text-ink-subtle">הנחה</span>
            <input
              className="w-16 rounded-lg border border-border px-2 py-1 text-center font-bold text-primary tabular-nums"
              value={item.discounted}
              onChange={(e) => onChange({ ...item, discounted: e.target.value })}
            />
            <span className="text-2xs text-ink-subtle">₪</span>
          </>
        ) : (
          // Every discounted price in the KB today is exactly the price
          // minus 10%, rounded up — this button fills that default so it
          // doesn't have to be computed by hand on a new line. It's a
          // starting point, not a rule: the field it fills stays a normal
          // editable number, same as every existing discounted price
          // (staff and the agent's kb_price_set can still set any value).
          <button
            type="button"
            onClick={() => onChange({ ...item, discounted: String(Math.ceil((Number(item.price) || 0) * 0.9)) })}
            className="rounded-lg border border-dashed border-border px-2 py-1 text-2xs font-bold text-ink-subtle hover:border-primary hover:text-primary"
          >
            + הנחה (10%-)
          </button>
        )}
      </div>
    )
  } else if (item.type === 'tiered_price') {
    const base = Number(item.base) || 0
    const step = Number(item.unit_price) || 0
    const lo = Number(item.min_units) || 1
    const hi = Number(item.max_units) || lo
    row = (
      <div className="flex min-w-0 flex-col gap-1.5 py-2 text-sm">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <input
            autoFocus={autoFocus}
            placeholder="לדוגמה: יחיד +"
            className="min-w-0 flex-1 rounded-lg border border-border px-2 py-1 text-ink-subtle"
            value={item.label}
            onChange={(e) => onChange({ ...item, label: e.target.value })}
          />
          <span className="text-2xs text-ink-subtle">בסיס</span>
          <input
            placeholder="0"
            className="w-16 rounded-lg border border-border px-2 py-1 text-center font-bold text-ink tabular-nums"
            value={item.base}
            onChange={(e) => onChange({ ...item, base: e.target.value })}
          />
          <span className="text-2xs text-ink-subtle">₪ + לכל יחידה</span>
          <input
            placeholder="0"
            className="w-16 rounded-lg border border-border px-2 py-1 text-center font-bold text-primary tabular-nums"
            value={item.unit_price}
            onChange={(e) => onChange({ ...item, unit_price: e.target.value })}
          />
          <span className="text-2xs text-ink-subtle">₪</span>
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <input
            placeholder="יחידה ביחיד (לדוגמה: ילד)"
            className="min-w-0 flex-1 rounded-lg border border-border px-2 py-1 text-2xs text-ink-subtle"
            value={item.unit_label_singular}
            onChange={(e) => onChange({ ...item, unit_label_singular: e.target.value })}
          />
          <input
            placeholder="יחידה ברבים (לדוגמה: ילדים)"
            className="min-w-0 flex-1 rounded-lg border border-border px-2 py-1 text-2xs text-ink-subtle"
            value={item.unit_label_plural}
            onChange={(e) => onChange({ ...item, unit_label_plural: e.target.value })}
          />
          <span className="text-2xs text-ink-subtle">טווח</span>
          <input
            className="w-10 rounded-lg border border-border px-1 py-1 text-center text-2xs tabular-nums"
            value={item.min_units}
            onChange={(e) => onChange({ ...item, min_units: e.target.value })}
          />
          <span className="text-2xs text-ink-subtle">עד</span>
          <input
            className="w-10 rounded-lg border border-border px-1 py-1 text-center text-2xs tabular-nums"
            value={item.max_units}
            onChange={(e) => onChange({ ...item, max_units: e.target.value })}
          />
        </div>
        {item.label && step > 0 && (
          <div className="text-2xs text-ink-faint">
            תצוגה לדוגמה: {item.label} {lo} {item.unit_label_singular || '1'}:{' '}
            {(base + lo * step).toLocaleString()} ש"ח
            {hi > lo && (
              <> · {item.label} {hi} {item.unit_label_plural || hi}: {(base + hi * step).toLocaleString()} ש"ח</>
            )}
          </div>
        )}
      </div>
    )
  } else {
    row = (
      <div className="flex min-w-0 gap-2 py-2 text-sm leading-relaxed">
        <span className="mt-1 shrink-0 font-extrabold text-primary">·</span>
        <Textarea
          rows={1}
          autoFocus={autoFocus}
          placeholder="כתבו כאן..."
          className="min-h-9 min-w-0 flex-1 break-words"
          value={item.text}
          onChange={(e) => onChange({ ...item, text: e.target.value })}
        />
      </div>
    )
  }

  // Destructive actions reveal on hover/keyboard-focus rather than sitting
  // permanently on screen. Before this, every row in the KB carried a
  // standing red "מחק" button — dozens per page — which made deletion the
  // single loudest element in a tool whose actual job is reading and
  // editing. group-hover covers the mouse; focus-within keeps it fully
  // reachable by keyboard (the button never leaves the DOM or the tab
  // order, it's only visually faded).
  const rowWithDelete = (
    <div className="group/row flex min-w-0 items-start gap-2">
      <div className="min-w-0 flex-1">{row}</div>
      {onDelete && (
        <div className="opacity-0 transition-opacity duration-150 group-hover/row:opacity-100 focus-within:opacity-100">
          <ConfirmButton
            onConfirm={onDelete}
            disabled={deleteDisabled}
            icon="trash"
            label=""
            size="xs"
            title={deleteDisabled ? 'יש הצעה ממתינה — אשרו או בטלו אותה קודם' : 'מחק שורה'}
          />
        </div>
      )}
    </div>
  )

  // Lift and displacement are inline styles written by useSortable straight
  // to the DOM node, never React classes — a drag must not re-render. `drag`
  // (ref/onPointerDown/style from useSortable's dragProps()) spreads onto
  // this same root, so the card's own background is the grab surface — see
  // the comment above this component. useSortable itself omits
  // onPointerDown while disabled, which is what the cursor class checks.
  const draggable = Boolean(drag?.onPointerDown)
  return (
    <div
      {...drag}
      className={`relative mb-2 rounded-lg border border-border-subtle bg-surface-raised px-3 last:mb-0 ${
        draggable ? 'cursor-grab active:cursor-grabbing' : ''
      }`}
      style={{
        ...drag?.style,
        ...(suggestion ? { outline: `2px solid ${SUGGESTION_BORDER}`, outlineOffset: 2, borderRadius: 10 } : null),
      }}
    >
      {/* Unsaved-local-edit mark. Suppressed whenever `suggestion` is set —
          the two states never render on the same row, see the caller. */}
      {dirty && (
        <span
          className="absolute inset-y-1.5 start-0 w-0.5 rounded-full bg-dirty"
          style={{ animation: 'dirty-mark-in var(--duration-base) var(--ease-out)' }}
        />
      )}
      {rowWithDelete}
      {suggestion && <ItemSuggestion suggestion={suggestion} />}
    </div>
  )
}

// Reverts to the last real value on blur if left blank, rather than
// committing — see updateSectionHeader's comment for why an empty header
// is unsafe, not just unnamed. Local `text` state (not a straight-through
// controlled input) is what makes "revert instead of save" possible.
function HeaderInput({ value, onCommit, disabled }) {
  const [text, setText] = useState(value)
  useEffect(() => setText(value), [value])
  return (
    <input
      value={text}
      disabled={disabled}
      placeholder="כותרת הקטגוריה"
      onChange={(e) => setText(e.target.value)}
      onBlur={() => {
        const trimmed = text.trim()
        if (trimmed && trimmed !== value) onCommit(trimmed)
        else setText(value)
      }}
      className="w-full rounded-lg border border-transparent bg-transparent px-1 py-0.5 text-lg font-bold text-ink hover:border-border focus-visible:border-primary focus-visible:bg-white disabled:cursor-not-allowed"
    />
  )
}

function SectionHeaderSuggestion({ proposal, pending }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div ref={ref} className="mb-2 rounded-lg px-2.5 py-2" style={{ background: SUGGESTION_BG }}>
      <div className="text-xs"><SuggestionDiff before={proposal.before} after={proposal.after} /></div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

function NewSectionSuggestion({ proposal, pending }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div
      ref={ref}
      className="flex flex-col justify-center gap-2 rounded-xl border border-dashed p-5"
      style={{ background: SUGGESTION_BG, borderColor: SUGGESTION_BORDER }}
    >
      <div className="text-xs font-bold" style={{ color: SUGGESTION_COLOR }}>קטגוריה חדשה: {proposal.after}</div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

function AddSectionCard({ disabled, onAdd }) {
  const [text, setText] = useState('')

  function submit() {
    const trimmed = text.trim()
    if (!trimmed) return
    onAdd(trimmed)
    setText('')
  }

  return (
    <div className="flex items-center gap-2 rounded-xl border border-dashed border-border bg-surface p-5">
      <input
        value={text}
        disabled={disabled}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && submit()}
        placeholder="כותרת הקטגוריה החדשה"
        className="min-w-0 flex-1 rounded-lg border border-border bg-white px-2.5 py-1.5 text-sm focus-visible:border-primary disabled:cursor-not-allowed"
      />
      <button
        type="button"
        disabled={disabled || !text.trim()}
        title={disabled ? 'יש הצעה ממתינה — אשרו או בטלו אותה קודם' : undefined}
        onClick={submit}
        className="shrink-0 rounded-lg border border-dashed border-border px-3 py-1.5 text-xs font-bold text-ink-subtle hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:opacity-40"
      >
        + קטגוריה חדשה
      </button>
    </div>
  )
}

function NewItemSuggestion({ proposal, pending }) {
  const ref = useRef(null)
  useEffect(() => scrollToAnchor(ref.current), [])
  return (
    <div
      ref={ref}
      className="mt-1 rounded-lg border border-dashed px-2.5 py-2"
      style={{ background: SUGGESTION_BG, borderColor: SUGGESTION_BORDER }}
    >
      <div className="text-xs font-bold" style={{ color: SUGGESTION_COLOR }}>{proposal.after}</div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

function AddItemRow({ disabled, onAdd }) {
  return (
    <div className="mt-2 flex flex-wrap gap-1.5 border-t border-border-subtle pt-2.5">
      {NEW_ITEM_TYPES.map(({ type, label, build }) => (
        <button
          key={type}
          type="button"
          disabled={disabled}
          title={disabled ? 'יש הצעה ממתינה — אשרו או בטלו אותה קודם' : undefined}
          onClick={() => onAdd(build())}
          className="rounded-lg border border-dashed border-border px-2.5 py-1 text-2xs font-bold text-ink-subtle hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:opacity-40"
        >
          + {label}
        </button>
      ))}
    </div>
  )
}

function SectionCard({
  section,
  sectionIdx,
  topicIdx,
  onItemChange,
  onItemDelete,
  onItemAdd,
  onItemsReorder,
  onHeaderChange,
  proposalPending,
  proposal,
  pending,
  searchTerm,
  autoFocusItemIdx,
  topicTitle,
  sectionDrag,
  kbDirty,
}) {
  // Own hook per card — items only ever move within their own section.
  // Called unconditionally (before the search early-return below) to
  // satisfy the rules of hooks.
  const itemSort = useSortable({
    length: section.items.length,
    onCommit: onItemsReorder,
    disabled: proposalPending || Boolean(searchTerm),
  })

  const headers = section.headers && section.headers.length > 0 ? section.headers : ['']
  const entries = sectionEntries(section, searchTerm)
  if (searchTerm && entries.length === 0) return null

  // kb_price_set / kb_hours_set / kb_text_set / kb_item_delete all anchor on
  // an existing item with the same {topic_idx, section_idx, item_idx} shape.
  const anchor = proposal?.anchor
  const isNewItemHere =
    !searchTerm && anchor?.kind === 'kb_item_new' && anchor.topic_idx === topicIdx && anchor.section_idx === sectionIdx
  const headerSuggestion =
    !searchTerm && anchor?.kind === 'kb_section' && anchor.topic_idx === topicIdx && anchor.section_idx === sectionIdx
      ? { before: proposal.before, after: proposal.after, warnings: proposal.warnings, destructive: proposal.destructive, ...pending }
      : null

  // Same grab-the-background model as item cards (see ItemEditor): no
  // handle, the card's own chrome starts the drag, its nested item cards'
  // own pointerdown handlers stop propagation so a press on an item never
  // also arms the section.
  const sectionDraggable = Boolean(sectionDrag?.onPointerDown)
  // Local edits only — a pending proposal never touches `kb`, so there's no
  // overlap to resolve against the section header's own suggestion outline.
  const isDirty = kbDirty?.section(topicIdx, sectionIdx) ?? false

  return (
    <div
      {...sectionDrag}
      className={`rounded-xl border p-5 shadow-[0_1px_2px_rgba(3,53,85,0.04)] ${
        isDirty ? 'border-dirty-border bg-white' : 'border-border bg-white'
      } ${sectionDraggable ? 'cursor-grab active:cursor-grabbing' : ''}`}
    >
      {topicTitle && (
        <div className="mb-1.5 inline-flex items-center rounded-full bg-surface px-2 py-0.5 text-2xs font-bold text-ink-subtle">
          {topicTitle}
        </div>
      )}
      <div className="mb-3 flex flex-col">
        {headers.map((h, hIdx) => (
          <HeaderInput
            key={hIdx}
            value={h}
            disabled={searchTerm || proposalPending}
            onCommit={(text) => onHeaderChange(hIdx, text)}
          />
        ))}
      </div>
      {headerSuggestion && <SectionHeaderSuggestion proposal={proposal} pending={pending} />}
      {entries.map(({ item, itemIdx }) => {
        const isAnchored =
          !searchTerm &&
          anchor?.kind === 'kb_item' &&
          anchor.topic_idx === topicIdx &&
          anchor.section_idx === sectionIdx &&
          anchor.item_idx === itemIdx
        return (
          <ItemEditor
            key={itemIdx}
            item={item}
            onChange={(next) => onItemChange(itemIdx, next)}
            onDelete={() => onItemDelete(itemIdx)}
            deleteDisabled={proposalPending}
            autoFocus={itemIdx === autoFocusItemIdx}
            drag={!searchTerm && itemSort.dragProps(itemIdx)}
            suggestion={
              isAnchored
                ? {
                    before: proposal.before,
                    after: proposal.after,
                    warnings: proposal.warnings,
                    destructive: proposal.destructive,
                    ...pending,
                  }
                : null
            }
            // The proposal outline wins on a row that's also locally dirty —
            // it's the more urgent, blocking state. Never stack both.
            dirty={!isAnchored && (kbDirty?.item(topicIdx, sectionIdx, itemIdx) ?? false)}
          />
        )
      })}
      {isNewItemHere && <NewItemSuggestion proposal={proposal} pending={pending} />}
      {!searchTerm && <AddItemRow disabled={proposalPending} onAdd={onItemAdd} />}
    </div>
  )
}

const TOPIC_ANCHOR_KINDS = ['kb_item', 'kb_item_new', 'kb_section', 'kb_section_new']

export default function KnowledgeBase() {
  const { proposal, status, error: proposalError, approve, reject } = usePendingProposal()
  const [kb, setKb] = useState(null)
  // KB has no backend draft/publish — a save writes straight to the bot's
  // files (see app.py's PUT /api/kb). "Dirty" here can only mean "differs
  // from what's on disk", so this is the doc as last fetched/saved, kept
  // untouched by every mutator (they all structuredClone `kb`, never
  // `baseline`) and used purely as a diff target — never rendered directly.
  const [baseline, setBaseline] = useState(null)
  const [activeTopic, setActiveTopic] = useState(
    TOPIC_ANCHOR_KINDS.includes(proposal?.anchor?.kind) ? proposal.anchor.topic_idx : 0
  )
  const [search, setSearch] = useState('')
  const [justAdded, setJustAdded] = useState(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)
  const [savedAt, setSavedAt] = useState(null)

  useEffect(() => {
    getKb()
      .then((data) => {
        setKb(data)
        setBaseline(data)
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  // Content diff against the last-saved doc — deliberately order-insensitive.
  // Items and sections have no stable id, so "dirty" is defined as "this
  // exact content doesn't exist anywhere in the corresponding baseline
  // scope" rather than "the value at this index changed". That means a
  // plain drag-to-reorder (items within a section, or whole section cards)
  // never lights up as an unsaved change — only an actual add/edit/delete
  // does. Self-corrects if an edit is undone back to its original value.
  // Cheap at this document's size (tens of KB).
  const kbDirty = useMemo(() => {
    if (!kb || !baseline) return { doc: false, section: () => false, item: () => false }

    const sectionKey = (s) => {
      const items = [...(s.items ?? [])].map((it) => JSON.stringify(it)).sort()
      return JSON.stringify({ headers: s.headers, items })
    }
    const sectionKeys = (topic) => (topic?.sections ?? []).map(sectionKey).sort()

    const doc =
      kb.topics.length !== baseline.topics.length ||
      kb.topics.some((t, ti) => {
        const bt = baseline.topics[ti]
        if (!bt || t.title !== bt.title) return true
        return JSON.stringify(sectionKeys(t)) !== JSON.stringify(sectionKeys(bt))
      })

    const section = (ti, si) => {
      const cur = kb.topics[ti]?.sections[si]
      const bt = baseline.topics[ti]
      if (!cur || !bt) return Boolean(cur) !== Boolean(bt)
      return !sectionKeys(bt).includes(sectionKey(cur))
    }

    // Searches the whole baseline topic, not just baseline.section[si] — a
    // dragged section keeps its own content but moves to a new si, so a
    // positional lookup here would compare it against a completely
    // unrelated baseline section and flag every row inside as dirty (this
    // is exactly the bug: section() above already searches content-wide,
    // this didn't). Uniqueness of item content within a topic is assumed;
    // a real KB has no reason to carry two identical rows.
    const item = (ti, si, ii) => {
      const cur = kb.topics[ti]?.sections[si]?.items[ii]
      if (!cur) return false
      const baseSections = baseline.topics[ti]?.sections ?? []
      const curKey = JSON.stringify(cur)
      return !baseSections.some((s) => (s.items ?? []).some((b) => JSON.stringify(b) === curKey))
    }

    return { doc, section, item }
  }, [kb, baseline])

  // If a KB proposal arrives while this section is already mounted (no
  // remount), jump to its topic tab and drop out of search so the proposal
  // is actually visible — a search filter could otherwise hide the very
  // card the agent is pointing at.
  useEffect(() => {
    if (TOPIC_ANCHOR_KINDS.includes(proposal?.anchor?.kind)) {
      setActiveTopic(proposal.anchor.topic_idx)
      setSearch('')
    }
  }, [proposal])

  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }
  const term = search.trim()

  function moveSection(topicIdx, fromIdx, toIdx) {
    if (fromIdx === toIdx) return
    setKb((prev) => {
      const next = structuredClone(prev)
      const sections = next.topics[topicIdx].sections
      const [moved] = sections.splice(fromIdx, 1)
      sections.splice(toIdx, 0, moved)
      return next
    })
    setSavedAt(null)
  }

  function deleteSection(topicIdx, sectionIdx) {
    setKb((prev) => {
      const next = structuredClone(prev)
      next.topics[topicIdx].sections.splice(sectionIdx, 1)
      return next
    })
    setSavedAt(null)
  }

  // The delete zone's hover-state label — the whole point is showing what's
  // about to go before releasing, since there's no confirm dialog behind
  // this (see useSortable's registerDeleteZone/describe wiring).
  function describeSection(sectionIdx) {
    const count = kb?.topics[activeTopic]?.sections[sectionIdx]?.items.length ?? 0
    return `מחיקת קטגוריה — ${count} ${count === 1 ? 'פריט' : 'פריטים'}`
  }

  // Sections only ever reorder among their siblings in the active topic, so
  // this one hook (not per-card, unlike items) covers the whole grid. Called
  // unconditionally, before the loading/error early returns below, to
  // satisfy the rules of hooks — length falls back to 0 until kb is loaded.
  const sectionSort = useSortable({
    length: kb?.topics[activeTopic]?.sections.length ?? 0,
    onCommit: (from, to) => moveSection(activeTopic, from, to),
    onDelete: (idx) => deleteSection(activeTopic, idx),
    describe: describeSection,
    disabled: Boolean(proposal) || Boolean(term),
  })

  if (loading) return <div className="text-sm text-ink-subtle">טוען מאגר ידע...</div>
  if (error) return <div className="text-sm text-danger">שגיאה בטעינת המאגר: {error}</div>
  if (!kb) return null

  const topic = kb.topics[activeTopic]
  const resultCount = term
    ? kb.topics.reduce((sum, t) => sum + t.sections.reduce((s, sec) => s + sectionEntries(sec, term).length, 0), 0)
    : null

  // A blank header isn't just an empty label — kb_render.render_topic()
  // writes headers as bare lines, and the member-facing bot's own reader
  // (dumb_bot/rule_bot.py parse_sections()) drops blank lines outright, so
  // an empty header would silently fold this section's items into whichever
  // one renders above it. HeaderInput enforces non-empty before calling
  // this; this function trusts that and just writes the array.
  function updateSectionHeader(topicIdx, sectionIdx, headerIdx, text) {
    setKb((prev) => {
      const next = structuredClone(prev)
      const section = next.topics[topicIdx].sections[sectionIdx]
      const headers = section.headers && section.headers.length > 0 ? [...section.headers] : []
      headers[headerIdx] = text
      section.headers = headers
      return next
    })
    setSavedAt(null)
  }

  // New sections are always created WITH a header, never blank-then-named —
  // same reasoning as updateSectionHeader above.
  function addSection(topicIdx, header) {
    setKb((prev) => {
      const next = structuredClone(prev)
      next.topics[topicIdx].sections.push({ headers: [header], items: [] })
      return next
    })
    setSavedAt(null)
  }

  function updateItem(topicIdx, sectionIdx, itemIdx, nextItem) {
    setKb((prev) => {
      const next = structuredClone(prev)
      next.topics[topicIdx].sections[sectionIdx].items[itemIdx] = nextItem
      return next
    })
    setSavedAt(null)
  }

  // Deletion, adding, and reordering are all disabled (see proposalPending
  // wiring below) while any agent proposal is pending — every KB anchor is
  // positional ({topic_idx, section_idx, item_idx}), so a local splice here
  // would silently retarget a pending proposal at the wrong row. The
  // apply-side fingerprint check would catch it, but only after the staff
  // member clicks approve on what looks like the right item. Adding always
  // appends (never inserts), so on its own it never shifts an existing
  // item's index — it's blocked anyway for consistency with delete/reorder.
  function deleteItem(topicIdx, sectionIdx, itemIdx) {
    setKb((prev) => {
      const next = structuredClone(prev)
      next.topics[topicIdx].sections[sectionIdx].items.splice(itemIdx, 1)
      return next
    })
    setSavedAt(null)
  }

  function addItem(topicIdx, sectionIdx, newItem) {
    let newIdx = 0
    setKb((prev) => {
      const next = structuredClone(prev)
      const items = next.topics[topicIdx].sections[sectionIdx].items
      newIdx = items.length
      items.push(newItem)
      return next
    })
    setSavedAt(null)
    setJustAdded({ topicIdx, sectionIdx, itemIdx: newIdx })
  }

  function moveItem(topicIdx, sectionIdx, fromIdx, toIdx) {
    if (fromIdx === toIdx) return
    setKb((prev) => {
      const next = structuredClone(prev)
      const items = next.topics[topicIdx].sections[sectionIdx].items
      const [moved] = items.splice(fromIdx, 1)
      items.splice(toIdx, 0, moved)
      return next
    })
    setSavedAt(null)
  }

  async function handleSave() {
    setSaving(true)
    setError(null)
    try {
      await saveKb(kb)
      setSavedAt(new Date())
      setBaseline(kb)
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div>
      <div className="mb-5 flex items-start justify-between">
        <div>
          <h1 className="m-0 mb-1 text-2xl font-extrabold">מאגר ידע</h1>
          <p className="m-0 text-sm text-ink-muted">
            התוכן שהבוט עונה ממנו לפניות לקוחות. שינוי כאן ועדכון שומר ומעדכן את הבוט מיידית.
          </p>
        </div>
        <div className="flex flex-col items-end gap-1.5">
          <Button size="lg" variant="primary" onClick={handleSave} disabled={saving}>
            {saving ? 'שומר…' : 'שמור ועדכן'}
          </Button>
          {kbDirty.doc ? (
            <Badge tone="dirty" icon="warning">
              שינויים לא שמורים
            </Badge>
          ) : (
            savedAt && (
              <span className="flex items-center gap-1 text-2xs font-bold text-success">
                <Icon name="check" className="h-3.5 w-3.5" />
                נשמר ועודכן אצל הבוט
              </span>
            )
          )}
          {error && (
            <span className="flex items-center gap-1 text-2xs font-bold text-danger">
              <Icon name="warning" className="h-3.5 w-3.5" />
              {error}
            </span>
          )}
        </div>
      </div>

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="relative max-w-90 min-w-55 flex-1">
          <Input
            icon="search"
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="חפשו בכל הקטגוריות — שעות, מחיר, כלל..."
            className={term ? 'pe-9' : ''}
          />
          {term && (
            <button
              type="button"
              onClick={() => setSearch('')}
              aria-label="נקה חיפוש"
              className="absolute end-2.5 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded-full text-ink-faint hover:bg-surface-sunken hover:text-ink-subtle"
            >
              <Icon name="close" className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        {term && (
          <span className="text-xs font-semibold text-ink-subtle">
            {resultCount > 0 ? `${resultCount} תוצאות` : 'אין תוצאות'}
          </span>
        )}
      </div>

      <div className={`mb-5.5 flex w-fit flex-wrap gap-2 rounded-xl bg-surface p-1.5 ${term ? 'opacity-40' : ''}`}>
        {kb.topics.map((t, i) => (
          <button
            key={t.file}
            onClick={() => {
              setActiveTopic(i)
              setSearch('')
            }}
            className={`rounded-lg px-4.5 py-2 text-sm font-bold ${
              i === activeTopic && !term ? 'bg-ink text-white' : 'text-ink-muted'
            }`}
          >
            {displayTitle(t.title, t.file)}
          </button>
        ))}
      </div>

      {term ? (
        <div className="flex flex-col gap-4.5">
          {resultCount === 0 && (
            <div className="text-sm text-ink-subtle">לא נמצאו תוצאות עבור "{term}"</div>
          )}
          {kb.topics.map((t, ti) => (
            <div key={t.file} className="grid grid-cols-2 gap-4.5">
              {t.sections.map((section, si) => (
                <SectionCard
                  key={si}
                  section={section}
                  sectionIdx={si}
                  topicIdx={ti}
                  onItemChange={(iIdx, next) => updateItem(ti, si, iIdx, next)}
                  onItemDelete={(iIdx) => deleteItem(ti, si, iIdx)}
                  proposalPending={Boolean(proposal)}
                  proposal={proposal}
                  pending={pending}
                  searchTerm={term}
                  topicTitle={displayTitle(t.title, t.file)}
                  kbDirty={kbDirty}
                />
              ))}
            </div>
          ))}
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-4.5">
            {topic.sections.map((section, sIdx) => {
              return (
                <SectionCard
                  key={sIdx}
                  section={section}
                  sectionIdx={sIdx}
                  topicIdx={activeTopic}
                  onItemChange={(iIdx, next) => updateItem(activeTopic, sIdx, iIdx, next)}
                  onItemDelete={(iIdx) => deleteItem(activeTopic, sIdx, iIdx)}
                  onItemAdd={(newItem) => addItem(activeTopic, sIdx, newItem)}
                  onItemsReorder={(from, to) => moveItem(activeTopic, sIdx, from, to)}
                  onHeaderChange={(hIdx, text) => updateSectionHeader(activeTopic, sIdx, hIdx, text)}
                  proposalPending={Boolean(proposal)}
                  proposal={proposal}
                  pending={pending}
                  searchTerm=""
                  autoFocusItemIdx={
                    justAdded && justAdded.topicIdx === activeTopic && justAdded.sectionIdx === sIdx
                      ? justAdded.itemIdx
                      : null
                  }
                  sectionDrag={sectionSort.dragProps(sIdx)}
                  kbDirty={kbDirty}
                />
              )
            })}
            {proposal?.anchor?.kind === 'kb_section_new' && proposal.anchor.topic_idx === activeTopic ? (
              <NewSectionSuggestion proposal={proposal} pending={pending} />
            ) : (
              <AddSectionCard disabled={Boolean(proposal)} onAdd={(header) => addSection(activeTopic, header)} />
            )}
          </div>
          {/* Portalled to <body> and position:fixed, deliberately outside the
              scroll container — a delete zone that lived inline (sticky
              bottom-0) added real height to the list and pushed scrollHeight
              past the actual content. Fixed to the viewport, it costs zero
              layout no matter its own size. Opacity is driven entirely by
              useSortable (registerDeleteZone/revealDeleteZone/
              setOverDeleteZone) — 0 whenever no section is being dragged.
              Modelled on Samsung's drag-to-delete: idle state is a plain
              grey circle — no red anywhere until something is actually
              about to be deleted, per his call that a permanently
              red-tinted control for an action that isn't happening yet
              reads as cheap. The hover-danger swap (background/border/
              color/scale) is written by useSortable's setOverDeleteZone,
              not here. The hit rect used for the actual drop test is this
              whole full-width wrapper (see useSortable step()) — generous
              on purpose — but the glow beneath it is a fixed, narrow width
              centred under the pill, not a full-bleed wash: "only in the
              middle of that side of the screen." */}
          {createPortal(
            <div
              ref={sectionSort.registerDeleteZone}
              style={{ opacity: 0 }}
              className="pointer-events-none fixed inset-x-0 bottom-0 z-50 flex h-36 flex-col items-center justify-end gap-2 pb-5 transition-opacity"
            >
              <div
                className="delete-zone-glow pointer-events-none absolute bottom-0 left-1/2 h-32 w-70 -translate-x-1/2 opacity-0 transition-opacity"
                style={{ background: 'radial-gradient(ellipse 50% 100% at 50% 100%, color-mix(in srgb, var(--color-danger) 55%, transparent) 0%, transparent 60%)' }}
              />
              <span className="delete-zone-count relative text-2xs font-bold text-ink-subtle">
                גררו קטגוריה לכאן למחיקה
              </span>
              <div className="delete-zone-pill relative flex h-13 w-13 items-center justify-center rounded-full border border-border bg-surface-raised text-ink-subtle shadow-md transition-transform">
                <Icon name="trash" className="h-5 w-5" strokeWidth={1.6} />
              </div>
            </div>,
            document.body
          )}
        </>
      )}
    </div>
  )
}
