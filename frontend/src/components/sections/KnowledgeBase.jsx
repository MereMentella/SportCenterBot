import { useEffect, useState } from 'react'
import { getKb, saveKb } from '../../api'

function ItemEditor({ item, onChange }) {
  if (item.type === 'hours') {
    return (
      <div className="flex items-center gap-2 border-b border-[#F0F6FB] py-2 text-[13.5px] last:border-0">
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
  }
  if (item.type === 'price') {
    return (
      <div className="flex items-center gap-2 border-b border-[#F0F6FB] py-2 text-[13.5px] last:border-0">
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
  }
  return (
    <div className="flex gap-2 border-b border-[#F0F6FB] py-2 text-[13.5px] leading-relaxed last:border-0">
      <span className="mt-1 font-extrabold text-[#21C2F8]">·</span>
      <textarea
        className="min-h-9 flex-1 resize-y rounded-lg border border-[#DFEBFA] px-2 py-1.5"
        value={item.text}
        onChange={(e) => onChange({ ...item, text: e.target.value })}
      />
    </div>
  )
}

function SectionCard({ section, onItemChange }) {
  const heading = section.headers && section.headers.length > 0 ? section.headers.join(' ') : 'כללי'
  return (
    <div className="rounded-2xl border border-[#DFEBFA] bg-white p-5">
      <div className="mb-3 text-[15px] font-bold">{heading}</div>
      {section.items.map((item, i) => (
        <ItemEditor key={i} item={item} onChange={(next) => onItemChange(i, next)} />
      ))}
    </div>
  )
}

export default function KnowledgeBase() {
  const [kb, setKb] = useState(null)
  const [activeTopic, setActiveTopic] = useState(0)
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
            onItemChange={(iIdx, next) => updateItem(sIdx, iIdx, next)}
          />
        ))}
      </div>
    </div>
  )
}
