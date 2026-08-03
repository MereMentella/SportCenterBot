import { useEffect, useRef, useState } from 'react'
import { getKb, saveKb } from '../../api'
import { usePendingProposal, scrollToAnchor } from '../../PendingProposalContext'
import SuggestionControls, { SuggestionDiff, SUGGESTION_BG, SUGGESTION_BORDER, SUGGESTION_COLOR } from '../SuggestionControls'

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

function DeleteItemButton({ onDelete, disabled }) {
  const [confirming, setConfirming] = useState(false)

  if (confirming) {
    return (
      <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          onClick={() => {
            onDelete()
            setConfirming(false)
          }}
          className="rounded-lg bg-danger px-2 py-1 text-2xs font-bold text-white hover:bg-danger-hover"
        >
          בטוח?
        </button>
        <button
          type="button"
          onClick={() => setConfirming(false)}
          className="rounded-lg border border-border px-2 py-1 text-2xs font-bold text-ink-subtle"
        >
          ביטול
        </button>
      </div>
    )
  }

  return (
    <button
      type="button"
      disabled={disabled}
      title={disabled ? 'יש הצעה ממתינה — אשרו או בטלו אותה קודם' : undefined}
      onClick={() => setConfirming(true)}
      className="shrink-0 rounded-lg border border-danger-border bg-white px-2 py-1 text-2xs font-bold text-danger hover:bg-danger-bg disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-white"
    >
      מחק
    </button>
  )
}

function ItemEditor({ item, onChange, onDelete, deleteDisabled, suggestion }) {
  let row
  if (item.type === 'hours') {
    row = (
      <div className="flex min-w-0 items-center gap-2 py-2 text-sm">
        <input
          className="w-32 shrink-0 rounded-lg border border-border px-2 py-1 text-ink-subtle"
          value={item.label}
          onChange={(e) => onChange({ ...item, label: e.target.value })}
        />
        <span className="text-ink-subtle">:</span>
        <input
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
          className="min-w-0 flex-1 rounded-lg border border-border px-2 py-1 text-ink-subtle"
          value={item.label}
          onChange={(e) => onChange({ ...item, label: e.target.value })}
        />
        <input
          className="w-16 rounded-lg border border-border px-2 py-1 text-center font-bold text-ink tabular-nums"
          value={item.price}
          onChange={(e) => onChange({ ...item, price: e.target.value })}
        />
        <span className="text-2xs text-ink-subtle">₪</span>
        {item.discounted !== undefined && (
          <>
            <span className="text-2xs text-ink-subtle">הנחה</span>
            <input
              className="w-16 rounded-lg border border-border px-2 py-1 text-center font-bold text-primary tabular-nums"
              value={item.discounted}
              onChange={(e) => onChange({ ...item, discounted: e.target.value })}
            />
            <span className="text-2xs text-ink-subtle">₪</span>
          </>
        )}
      </div>
    )
  } else {
    row = (
      <div className="flex min-w-0 gap-2 py-2 text-sm leading-relaxed">
        <span className="mt-1 shrink-0 font-extrabold text-primary">·</span>
        <textarea
          className="min-h-9 min-w-0 flex-1 resize-y break-words rounded-lg border border-border px-2 py-1.5"
          value={item.text}
          onChange={(e) => onChange({ ...item, text: e.target.value })}
        />
      </div>
    )
  }

  const rowWithDelete = onDelete ? (
    <div className="flex min-w-0 items-center gap-2">
      <div className="min-w-0 flex-1">{row}</div>
      <DeleteItemButton onDelete={onDelete} disabled={deleteDisabled} />
    </div>
  ) : (
    row
  )

  if (!suggestion) {
    return <div className="border-b border-border-subtle last:border-0">{rowWithDelete}</div>
  }
  return (
    <div
      className="rounded-lg border-b border-border-subtle last:border-0"
      style={{ outline: `2px solid ${SUGGESTION_BORDER}`, outlineOffset: 2 }}
    >
      {rowWithDelete}
      <ItemSuggestion suggestion={suggestion} />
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

function SectionCard({ section, sectionIdx, topicIdx, onItemChange, onItemDelete, proposalPending, proposal, pending }) {
  const heading = section.headers && section.headers.length > 0 ? section.headers.join(' ') : 'כללי'
  // kb_price_set / kb_hours_set / kb_text_set / kb_item_delete all anchor on
  // an existing item with the same {topic_idx, section_idx, item_idx} shape.
  const anchor = proposal?.anchor
  const isNewItemHere =
    anchor?.kind === 'kb_item_new' && anchor.topic_idx === topicIdx && anchor.section_idx === sectionIdx

  return (
    <div className="rounded-xl border border-border bg-white p-5 shadow-[0_1px_2px_rgba(3,53,85,0.04)]">
      <div className="mb-3 text-lg font-bold">{heading}</div>
      {section.items.map((item, i) => {
        const isAnchored =
          anchor?.kind === 'kb_item' &&
          anchor.topic_idx === topicIdx &&
          anchor.section_idx === sectionIdx &&
          anchor.item_idx === i
        return (
          <ItemEditor
            key={i}
            item={item}
            onChange={(next) => onItemChange(i, next)}
            onDelete={() => onItemDelete(i)}
            deleteDisabled={proposalPending}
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
          />
        )
      })}
      {isNewItemHere && <NewItemSuggestion proposal={proposal} pending={pending} />}
    </div>
  )
}

export default function KnowledgeBase() {
  const { proposal, status, error: proposalError, approve, reject } = usePendingProposal()
  const [kb, setKb] = useState(null)
  const [activeTopic, setActiveTopic] = useState(
    ['kb_item', 'kb_item_new'].includes(proposal?.anchor?.kind) ? proposal.anchor.topic_idx : 0
  )
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)
  const [savedAt, setSavedAt] = useState(null)

  useEffect(() => {
    getKb()
      .then((data) => setKb(data))
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  // If a KB proposal arrives while this section is already mounted (no
  // remount), jump to its topic tab too.
  useEffect(() => {
    if (['kb_item', 'kb_item_new'].includes(proposal?.anchor?.kind)) {
      setActiveTopic(proposal.anchor.topic_idx)
    }
  }, [proposal])

  const pending = { status, error: proposalError, onApprove: approve, onReject: reject }

  if (loading) return <div className="text-sm text-ink-subtle">טוען מאגר ידע...</div>
  if (error) return <div className="text-sm text-danger">שגיאה בטעינת המאגר: {error}</div>
  if (!kb) return null

  const topic = kb.topics[activeTopic]

  function updateItem(sectionIdx, itemIdx, nextItem) {
    setKb((prev) => {
      const next = structuredClone(prev)
      next.topics[activeTopic].sections[sectionIdx].items[itemIdx] = nextItem
      return next
    })
    setSavedAt(null)
  }

  // Deletion is disabled (see SectionCard's proposalPending prop) while any
  // agent proposal is pending — every KB anchor is positional
  // ({topic_idx, section_idx, item_idx}), so a local splice here would
  // silently retarget a pending proposal at the wrong row. The apply-side
  // fingerprint check would catch it, but only after the staff member
  // clicks approve on what looks like the right item.
  function deleteItem(sectionIdx, itemIdx) {
    setKb((prev) => {
      const next = structuredClone(prev)
      next.topics[activeTopic].sections[sectionIdx].items.splice(itemIdx, 1)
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
        <div className="flex flex-col items-end gap-1">
          <button
            onClick={handleSave}
            disabled={saving}
            className="rounded-lg bg-primary px-5 py-2.5 text-sm font-bold text-white disabled:opacity-50"
          >
            {saving ? 'שומר...' : 'שמור ועדכן'}
          </button>
          {savedAt && (
            <span className="text-2xs text-success">✓ נשמר ועודכן אצל הבוט</span>
          )}
          {error && <span className="text-2xs text-danger">{error}</span>}
        </div>
      </div>

      <div className="mb-5.5 flex w-fit flex-wrap gap-2 rounded-xl bg-surface p-1.5">
        {kb.topics.map((t, i) => (
          <button
            key={t.file}
            onClick={() => setActiveTopic(i)}
            className={`rounded-lg px-4.5 py-2 text-sm font-bold ${
              i === activeTopic ? 'bg-ink text-white' : 'text-ink-muted'
            }`}
          >
            {t.title}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-2 gap-4.5">
        {topic.sections.map((section, sIdx) => (
          <SectionCard
            key={sIdx}
            section={section}
            sectionIdx={sIdx}
            topicIdx={activeTopic}
            onItemChange={(iIdx, next) => updateItem(sIdx, iIdx, next)}
            onItemDelete={(iIdx) => deleteItem(sIdx, iIdx)}
            proposalPending={Boolean(proposal)}
            proposal={proposal}
            pending={pending}
          />
        ))}
      </div>
    </div>
  )
}
