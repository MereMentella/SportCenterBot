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
      <div className="text-[12.5px]"><SuggestionDiff before={suggestion.before} after={suggestion.after} /></div>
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

function ItemEditor({ item, onChange, suggestion }) {
  let row
  if (item.type === 'hours') {
    row = (
      <div className="flex items-center gap-2 py-2 text-[13.5px]">
        <input
          className="w-32 rounded-lg border border-[#DFEBFA] px-2 py-1 text-[#5b7b8f]"
          value={item.label}
          onChange={(e) => onChange({ ...item, label: e.target.value })}
        />
        <span className="text-[#5b7b8f]">:</span>
        <input
          className="flex-1 rounded-lg border border-[#DFEBFA] px-2 py-1 font-bold text-[#033555]"
          value={item.value}
          onChange={(e) => onChange({ ...item, value: e.target.value })}
        />
      </div>
    )
  } else if (item.type === 'price') {
    row = (
      <div className="flex items-center gap-2 py-2 text-[13.5px]">
        <input
          className="flex-1 rounded-lg border border-[#DFEBFA] px-2 py-1 text-[#5b7b8f]"
          value={item.label}
          onChange={(e) => onChange({ ...item, label: e.target.value })}
        />
        <input
          className="w-16 rounded-lg border border-[#DFEBFA] px-2 py-1 text-center font-bold text-[#033555]"
          value={item.price}
          onChange={(e) => onChange({ ...item, price: e.target.value })}
        />
        <span className="text-[11.5px] text-[#5b7b8f]">₪</span>
        {item.discounted !== undefined && (
          <>
            <span className="text-[11.5px] text-[#5b7b8f]">הנחה</span>
            <input
              className="w-16 rounded-lg border border-[#DFEBFA] px-2 py-1 text-center font-bold text-[#21C2F8]"
              value={item.discounted}
              onChange={(e) => onChange({ ...item, discounted: e.target.value })}
            />
            <span className="text-[11.5px] text-[#5b7b8f]">₪</span>
          </>
        )}
      </div>
    )
  } else {
    row = (
      <div className="flex gap-2 py-2 text-[13.5px] leading-relaxed">
        <span className="mt-1 font-extrabold text-[#21C2F8]">·</span>
        <textarea
          className="min-h-9 flex-1 resize-y rounded-lg border border-[#DFEBFA] px-2 py-1.5"
          value={item.text}
          onChange={(e) => onChange({ ...item, text: e.target.value })}
        />
      </div>
    )
  }

  if (!suggestion) {
    return <div className="border-b border-[#F0F6FB] last:border-0">{row}</div>
  }
  return (
    <div
      className="rounded-lg border-b border-[#F0F6FB] last:border-0"
      style={{ outline: `2px solid ${SUGGESTION_BORDER}`, outlineOffset: 2 }}
    >
      {row}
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
      <div className="text-[12.5px] font-bold" style={{ color: SUGGESTION_COLOR }}>{proposal.after}</div>
      <SuggestionControls warnings={proposal.warnings} destructive={proposal.destructive} {...pending} />
    </div>
  )
}

function SectionCard({ section, sectionIdx, topicIdx, onItemChange, proposal, pending }) {
  const heading = section.headers && section.headers.length > 0 ? section.headers.join(' ') : 'כללי'
  // kb_price_set / kb_hours_set / kb_text_set / kb_item_delete all anchor on
  // an existing item with the same {topic_idx, section_idx, item_idx} shape.
  const anchor = proposal?.anchor
  const isNewItemHere =
    anchor?.kind === 'kb_item_new' && anchor.topic_idx === topicIdx && anchor.section_idx === sectionIdx

  return (
    <div className="rounded-2xl border border-[#DFEBFA] bg-white p-5">
      <div className="mb-3 text-[15px] font-bold">{heading}</div>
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

  if (loading) return <div className="text-[13.5px] text-[#5b7b8f]">טוען מאגר ידע...</div>
  if (error) return <div className="text-[13.5px] text-[#C6431E]">שגיאה בטעינת המאגר: {error}</div>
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
          <p className="m-0 text-[13.5px] text-[#3E87B7]">
            התוכן שהבוט עונה ממנו לפניות לקוחות. שינוי כאן ועדכון שומר ומעדכן את הבוט מיידית.
          </p>
        </div>
        <div className="flex flex-col items-end gap-1">
          <button
            onClick={handleSave}
            disabled={saving}
            className="rounded-lg bg-[#21C2F8] px-5 py-2.5 text-[13.5px] font-bold text-white disabled:opacity-50"
          >
            {saving ? 'שומר...' : 'שמור ועדכן'}
          </button>
          {savedAt && (
            <span className="text-[11.5px] text-[#27AE60]">✓ נשמר ועודכן אצל הבוט</span>
          )}
          {error && <span className="text-[11.5px] text-[#C6431E]">{error}</span>}
        </div>
      </div>

      <div className="mb-5.5 flex w-fit flex-wrap gap-2 rounded-xl bg-[#F5FAFE] p-1.5">
        {kb.topics.map((t, i) => (
          <button
            key={t.file}
            onClick={() => setActiveTopic(i)}
            className={`rounded-lg px-4.5 py-2 text-[13.5px] font-bold ${
              i === activeTopic ? 'bg-[#033555] text-white' : 'text-[#3E87B7]'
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
            proposal={proposal}
            pending={pending}
          />
        ))}
      </div>
    </div>
  )
}
