import { useEffect, useRef, useState } from 'react'
import { getAgentActions, proposeAgentChange, resetAgentSession } from '../api'
import { usePendingProposal, prefersReducedMotion } from '../PendingProposalContext'
import { SUGGESTION_COLOR, SUGGESTION_BG } from './SuggestionControls'

export default function AgentPanel({ open, onToggle, onJumpToSection, sessionId, onSessionId }) {
  const [history, setHistory] = useState([])
  const [input, setInput] = useState('')
  const [stage, setStage] = useState(null) // null | 'routing' | 'drafting'
  const [actions, setActions] = useState([])
  const { proposal, status, error, propose, clear } = usePendingProposal()

  const textareaRef = useRef(null)

  useEffect(() => {
    getAgentActions().then(setActions).catch(() => {})
  }, [])

  async function handleSend(text) {
    const message = (text ?? input).trim()
    if (!message || stage) return
    setInput('')
    if (textareaRef.current) textareaRef.current.style.height = 'auto'
    setHistory((h) => [...h, { role: 'staff', text: message }])
    setStage('routing')
    try {
      // Two visible beats: routing to an action, then drafting its params —
      // the two real LLM calls propose() makes under the hood, surfaced so
      // the extra latency reads as work rather than lag.
      const routingTimer = setTimeout(() => setStage('drafting'), 700)
      const result = await proposeAgentChange(message, sessionId)
      clearTimeout(routingTimer)

      // The backend mints a session id on first contact — every response
      // carries it back so the next request can send it and get memory.
      if (result.session_id && result.session_id !== sessionId) onSessionId?.(result.session_id)

      if (result.action === 'cancelled') {
        setHistory((h) => [...h, { role: 'agent', text: result.message }])
        clear()
      } else if (result.action === 'clarify') {
        // No proposal_id, nothing stored client-side — the backend holds
        // the open task. Whatever the staff member types next is sent as a
        // plain follow-up and the server resolves it as the answer.
        setHistory((h) => [...h, { role: 'agent', text: result.question }])
      } else if (result.action === 'abandoned') {
        setHistory((h) => [...h, { role: 'agent', text: result.message }])
      } else if (result.action === 'answer') {
        // A genuine question, not a data change — plain text back, no
        // proposal card, no task state to track.
        setHistory((h) => [...h, { role: 'agent', text: result.answer }])
      } else if (result.action === 'unsupported') {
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

  async function handleNewConversation() {
    if (sessionId) resetAgentSession(sessionId).catch(() => {})
    setHistory([])
    clear()
  }

  const groupedActions = actions.reduce((acc, a) => {
    ;(acc[a.label] ??= []).push(a)
    return acc
  }, {})

  const reduceMotion = prefersReducedMotion()

  return (
    <div
      className={`flex h-full shrink-0 flex-col overflow-hidden border-s border-border bg-surface ${
        reduceMotion ? '' : 'transition-[width] duration-200 ease-out'
      }`}
      style={{ width: open ? 380 : 56 }}
    >
      {!open ? (
        <button
          onClick={onToggle}
          className="flex h-full w-14 shrink-0 flex-col items-center justify-center gap-2.5 hover:bg-primary/10"
        >
          <span className="flex h-6.5 w-6.5 items-center justify-center rounded-full bg-primary text-2xs font-extrabold text-ink">
            AI
          </span>
          <span className="text-xs font-bold text-ink-muted" style={{ writingMode: 'vertical-rl' }}>
            סוכן
          </span>
        </button>
      ) : (
        <div className="flex h-full w-[380px] shrink-0 flex-col">
      <div className="flex shrink-0 items-center justify-between border-b border-border px-4.5 py-4">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-primary text-xs font-extrabold text-ink">
            AI
          </span>
          <div>
            <div className="text-sm font-bold">סוכן הפעולות</div>
            <div className="text-2xs text-ink-muted">מנסח בקשה, מבקש אישור לפני שינוי</div>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          {history.length > 0 && (
            <button
              onClick={handleNewConversation}
              title="שיחה חדשה"
              className="flex h-7 items-center justify-center rounded-lg border border-border bg-white px-2 text-2xs font-bold text-ink-muted hover:bg-border"
            >
              שיחה חדשה
            </button>
          )}
          <button
            onClick={onToggle}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border bg-white text-sm text-ink-muted hover:bg-border"
          >
            ›
          </button>
        </div>
      </div>

      <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4.5">
        {history.length === 0 && (
          <div className="flex flex-col gap-2.5">
            <div className="text-xs text-ink-faint">אפשר לכתוב בקשה חופשית, או לבחור דוגמה:</div>
            {Object.entries(groupedActions).map(([label, group]) => (
              <div key={label}>
                <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">{label}</div>
                <div className="flex flex-wrap gap-1.5">
                  {group.flatMap((a) => a.examples).map((ex, i) => (
                    <button
                      key={i}
                      onClick={() => handleSend(ex)}
                      className="rounded-full border border-border bg-white px-3 py-1.5 text-xs text-ink-muted hover:bg-border"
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
            <div key={i} className="max-w-[88%] self-end rounded-xl rounded-tl-sm bg-border px-3.5 py-2.5 text-sm leading-relaxed">
              {m.text}
            </div>
          ) : (
            <div key={i} className="max-w-[92%] self-start rounded-xl rounded-tr-sm border border-border bg-white px-3.5 py-2.5 text-sm leading-relaxed">
              {m.text}
            </div>
          )
        )}
        {stage && (
          <div className="self-start text-xs text-ink-faint">
            {stage === 'routing' ? 'מנתח את הבקשה…' : 'מנסח את השינוי…'}
          </div>
        )}

        {proposal && (
          <div
            className={`overflow-hidden rounded-xl border ${reduceMotion ? '' : 'animate-[suggestion-in_180ms_ease-out]'}`}
            style={{ borderColor: SUGGESTION_COLOR }}
          >
            <button
              onClick={() => onJumpToSection(proposal.section)}
              className="block w-full px-3.5 py-2 text-right text-2xs font-bold text-ink hover:opacity-90"
              style={{ background: SUGGESTION_BG }}
            >
              משפיע על: {proposal.label} ‹
            </button>
            <div className="flex flex-col gap-2 p-3.5">
              <div>
                <div className="mb-0.5 text-2xs font-bold text-ink-muted">לפני</div>
                <div className="text-sm text-ink-subtle">{proposal.before}</div>
              </div>
              <div>
                <div className="mb-0.5 text-2xs font-bold text-ink-muted">אחרי</div>
                <div className="text-sm font-bold text-ink">{proposal.after}</div>
              </div>
              <div className="text-2xs text-ink-faint">
                {status === 'applying' ? 'מעדכן…' : status === 'error' ? `שגיאה: ${error}` : 'האישור נמצא במיקום השינוי, בעמוד'}
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-end gap-2 border-t border-border p-3.5">
        <textarea
          ref={textareaRef}
          rows={1}
          value={input}
          onChange={(e) => {
            setInput(e.target.value)
            e.target.style.height = 'auto'
            e.target.style.height = `${Math.min(e.target.scrollHeight, 160)}px`
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              handleSend()
            }
          }}
          placeholder="כתבו בקשה, למשל: עדכן שעות בריכה ליום שישי ל-8-17"
          className="min-h-10 max-h-40 flex-1 resize-none overflow-y-auto rounded-lg border border-border bg-white px-3 py-2.5 text-sm text-ink focus-visible:border-primary"
        />
        <button
          onClick={() => handleSend()}
          disabled={!!stage}
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-ink text-white hover:bg-ink-hover disabled:opacity-50"
        >
          ←
        </button>
      </div>
        </div>
      )}
    </div>
  )
}
