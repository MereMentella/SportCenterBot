import { useEffect, useState } from 'react'
import { getAgentActions, proposeAgentChange } from '../api'
import { usePendingProposal } from '../PendingProposalContext'
import { SUGGESTION_COLOR } from './SuggestionControls'

export default function AgentPanel({ open, onToggle, onJumpToSection }) {
  const [history, setHistory] = useState([])
  const [input, setInput] = useState('')
  const [stage, setStage] = useState(null) // null | 'routing' | 'drafting'
  const [actions, setActions] = useState([])
  const { proposal, status, error, propose } = usePendingProposal()

  useEffect(() => {
    getAgentActions().then(setActions).catch(() => {})
  }, [])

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

  async function handleSend(text) {
    const message = (text ?? input).trim()
    if (!message || stage) return
    setInput('')
    setHistory((h) => [...h, { role: 'staff', text: message }])
    setStage('routing')
    try {
      // Two visible beats: routing to an action, then drafting its params —
      // the two real LLM calls propose() makes under the hood, surfaced so
      // the extra latency reads as work rather than lag.
      const routingTimer = setTimeout(() => setStage('drafting'), 700)
      const result = await proposeAgentChange(message)
      clearTimeout(routingTimer)

      if (result.action === 'unsupported') {
        setHistory((h) => [...h, { role: 'agent', text: result.reason || 'לא הבנתי את הבקשה, אפשר לנסח מחדש?' }])
      } else {
        setHistory((h) => [...h, { role: 'agent', text: `הצעה מוכנה — ${result.label}`, proposalId: result.proposal_id }])
        propose(result)
        // The moment a proposal is ready, jump the content pane to where it
        // will land — the approve/reject controls live there, not here.
        onJumpToSection(result.section)
      }
    } catch (e) {
      setHistory((h) => [...h, { role: 'agent', text: `שגיאה: ${e.message}` }])
    } finally {
      setStage(null)
    }
  }

  const groupedActions = actions.reduce((acc, a) => {
    ;(acc[a.label] ??= []).push(a)
    return acc
  }, {})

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
          <div className="flex flex-col gap-2.5">
            <div className="text-[12.5px] text-[#8FB7D6]">אפשר לכתוב בקשה חופשית, או לבחור דוגמה:</div>
            {Object.entries(groupedActions).map(([label, group]) => (
              <div key={label}>
                <div className="mb-1 text-[10.5px] font-bold uppercase tracking-wide text-[#8FB7D6]">{label}</div>
                <div className="flex flex-wrap gap-1.5">
                  {group.flatMap((a) => a.examples).map((ex, i) => (
                    <button
                      key={i}
                      onClick={() => handleSend(ex)}
                      className="rounded-full border border-[#DFEBFA] bg-white px-3 py-1.5 text-[12px] text-[#3E87B7] hover:bg-[#DFEBFA]"
                    >
                      {ex}
                    </button>
                  ))}
                </div>
              </div>
            ))}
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
        {stage && (
          <div className="self-start text-[12.5px] text-[#8FB7D6]">
            {stage === 'routing' ? 'מנתח את הבקשה…' : 'מנסח את השינוי…'}
          </div>
        )}

        {proposal && (
          <div className="overflow-hidden rounded-xl border" style={{ borderColor: SUGGESTION_COLOR }}>
            <button
              onClick={() => onJumpToSection(proposal.section)}
              className="block w-full px-3.5 py-2 text-right text-[11.5px] font-bold text-[#033555] hover:opacity-90"
              style={{ background: '#F3F0FF' }}
            >
              משפיע על: {proposal.label} ‹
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
              <div className="text-[11.5px] text-[#8FB7D6]">
                {status === 'applying' ? 'מעדכן…' : status === 'error' ? `שגיאה: ${error}` : 'האישור נמצא במיקום השינוי, בעמוד'}
              </div>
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
          onClick={() => handleSend()}
          disabled={!!stage}
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[#033555] text-white hover:bg-[#0a4a70] disabled:opacity-50"
        >
          ←
        </button>
      </div>
    </div>
  )
}
