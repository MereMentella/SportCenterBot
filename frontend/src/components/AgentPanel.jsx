import { useState } from 'react'
import { applyAgentProposal, proposeAgentChange } from '../api'

const TARGET_LABEL = { notice: 'הודעות מיוחדות', kb_price: 'מאגר ידע' }
const TARGET_SECTION = { notice: 'special', kb_price: 'kb' }

export default function AgentPanel({ open, onToggle, onJumpToSection }) {
  const [history, setHistory] = useState([])
  const [proposal, setProposal] = useState(null)
  const [status, setStatus] = useState(null) // null | 'applying' | 'applied' | 'cancelled' | 'error'
  const [error, setError] = useState(null)
  const [input, setInput] = useState('')
  const [thinking, setThinking] = useState(false)

  if (!open) {
    return (
      <button
        onClick={onToggle}
        className="flex h-full w-14 shrink-0 flex-col items-center justify-center gap-2.5 border-s border-[#DFEBFA] bg-[#F5FAFE] hover:bg-[#21C2F8]/10"
      >
        <span className="flex h-6.5 w-6.5 items-center justify-center rounded-full bg-[#21C2F8] text-[10px] font-extrabold text-[#033555]">
          AI
        </span>
        <span className="text-xs font-bold text-[#3E87B7]" style={{ writingMode: 'vertical-rl' }}>
          סוכן
        </span>
      </button>
    )
  }

  async function handleSend() {
    const message = input.trim()
    if (!message || thinking) return
    setInput('')
    setHistory((h) => [...h, { role: 'staff', text: message }])
    setProposal(null)
    setStatus(null)
    setError(null)
    setThinking(true)
    try {
      const result = await proposeAgentChange(message)
      if (result.target === 'unsupported') {
        setHistory((h) => [...h, { role: 'agent', text: result.reason || 'לא הבנתי את הבקשה, אפשר לנסח מחדש?' }])
      } else {
        setHistory((h) => [...h, { role: 'agent', text: 'הנה השינוי המוצע:' }])
        setProposal(result)
      }
    } catch (e) {
      setHistory((h) => [...h, { role: 'agent', text: `שגיאה: ${e.message}` }])
    } finally {
      setThinking(false)
    }
  }

  async function handleApprove() {
    setStatus('applying')
    try {
      await applyAgentProposal(proposal)
      setStatus('applied')
    } catch (e) {
      setError(e.message)
      setStatus('error')
    }
  }

  function handleCancel() {
    setStatus('cancelled')
  }

  return (
    <div className="flex h-full w-[380px] shrink-0 flex-col border-s border-[#DFEBFA] bg-[#F5FAFE]">
      <div className="flex shrink-0 items-center justify-between border-b border-[#DFEBFA] px-4.5 py-4">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[#21C2F8] text-xs font-extrabold text-[#033555]">
            AI
          </span>
          <div>
            <div className="text-sm font-bold">סוכן הפעולות</div>
            <div className="text-[11px] text-[#3E87B7]">מנסח בקשה, מבקש אישור לפני שינוי</div>
          </div>
        </div>
        <button
          onClick={onToggle}
          className="flex h-7 w-7 items-center justify-center rounded-lg border border-[#DFEBFA] bg-white text-sm text-[#3E87B7] hover:bg-[#DFEBFA]"
        >
          ›
        </button>
      </div>

      <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4.5">
        {history.length === 0 && (
          <div className="text-[12.5px] text-[#8FB7D6]">
            לדוגמה: "תכתוב הודעה שהבריכה סגורה היום לתחזוקה" או "תעדכן את מחיר הכניסה החד פעמית לבריכה ל-45 שקל"
          </div>
        )}
        {history.map((m, i) =>
          m.role === 'staff' ? (
            <div key={i} className="max-w-[88%] self-end rounded-xl rounded-tl-sm bg-[#DFEBFA] px-3.5 py-2.5 text-[13.5px] leading-relaxed">
              {m.text}
            </div>
          ) : (
            <div key={i} className="max-w-[92%] self-start rounded-xl rounded-tr-sm border border-[#DFEBFA] bg-white px-3.5 py-2.5 text-[13.5px] leading-relaxed">
              {m.text}
            </div>
          )
        )}
        {thinking && <div className="self-start text-[12.5px] text-[#8FB7D6]">חושב...</div>}

        {proposal && (
          <div className="overflow-hidden rounded-xl border border-[#21C2F8] bg-white">
            <button
              onClick={() => onJumpToSection(TARGET_SECTION[proposal.target])}
              className="block w-full bg-[#DFEBFA] px-3.5 py-2 text-right text-[11.5px] font-bold text-[#033555] hover:bg-[#c9e0f6]"
            >
              משפיע על: {TARGET_LABEL[proposal.target]} ‹
            </button>
            <div className="flex flex-col gap-2 p-3.5">
              <div>
                <div className="mb-0.5 text-[10.5px] font-bold text-[#3E87B7]">לפני</div>
                <div className="text-[13px] text-[#5b7b8f]">{proposal.before}</div>
              </div>
              <div>
                <div className="mb-0.5 text-[10.5px] font-bold text-[#3E87B7]">אחרי</div>
                <div className="text-[13px] font-bold text-[#033555]">{proposal.after}</div>
              </div>

              {status === null && (
                <div className="mt-1.5 flex gap-2">
                  <button
                    onClick={handleApprove}
                    className="flex-1 rounded-lg bg-[#21C2F8] py-2.5 text-[13px] font-bold text-[#033555] hover:bg-[#0fb3ea]"
                  >
                    אישור ועדכון
                  </button>
                  <button
                    onClick={handleCancel}
                    className="flex-1 rounded-lg border border-[#DFEBFA] bg-white py-2.5 text-[13px] font-bold text-[#033555] hover:bg-[#F5FAFE]"
                  >
                    ביטול
                  </button>
                </div>
              )}
              {status === 'applying' && <div className="mt-1 text-[12.5px] text-[#3E87B7]">מעדכן...</div>}
              {status === 'applied' && <div className="mt-1 text-[12.5px] font-bold text-[#1f8a44]">✓ העדכון בוצע במאגר</div>}
              {status === 'cancelled' && <div className="mt-1 text-[12.5px] font-bold text-[#8a5b1f]">השינוי בוטל, לא נשמר</div>}
              {status === 'error' && <div className="mt-1 text-[12.5px] font-bold text-[#C6431E]">שגיאה: {error}</div>}
            </div>
          </div>
        )}
      </div>

      <div className="flex shrink-0 gap-2 border-t border-[#DFEBFA] p-3.5">
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && handleSend()}
          placeholder="כתבו בקשה, למשל: עדכן שעות בריכה ליום שישי ל-8-17"
          className="h-10 flex-1 rounded-lg border border-[#DFEBFA] bg-white px-3 text-[13px] text-[#033555] outline-none"
        />
        <button
          onClick={handleSend}
          disabled={thinking}
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[#033555] text-white hover:bg-[#0a4a70] disabled:opacity-50"
        >
          ←
        </button>
      </div>
    </div>
  )
}
