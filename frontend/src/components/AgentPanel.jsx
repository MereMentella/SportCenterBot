import { useEffect, useRef, useState } from 'react'
import { getAgentActions, proposeAgentChange, resetAgentSession } from '../api'
import { usePendingProposal, prefersReducedMotion } from '../PendingProposalContext'
import { SUGGESTION_COLOR, SUGGESTION_BG } from './SuggestionControls'
import Icon from './ui/Icon'
import Button from './ui/Button'
import { Textarea } from './ui/Input'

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
          className="flex h-full w-14 shrink-0 flex-col items-center justify-center gap-2.5 hover:bg-primary-subtle"
          title="פתח את סוכן הפעולות"
        >
          <span className="flex h-7 w-7 items-center justify-center rounded-full bg-primary text-white shadow-xs">
            <Icon name="sparkle" className="h-4 w-4" />
          </span>
          <span className="text-xs font-bold text-ink-muted" style={{ writingMode: 'vertical-rl' }}>
            סוכן
          </span>
        </button>
      ) : (
        <div className="flex h-full w-[380px] shrink-0 flex-col">
      <div className="flex shrink-0 items-center justify-between border-b border-border px-4.5 py-4">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-primary text-white shadow-xs">
            <Icon name="sparkle" className="h-4.5 w-4.5" />
          </span>
          <div>
            <div className="text-sm font-bold">סוכן הפעולות</div>
            <div className="text-2xs text-ink-subtle">מנסח בקשה, מבקש אישור לפני שינוי</div>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          {history.length > 0 && (
            <Button size="xs" variant="secondary" icon="refresh" onClick={handleNewConversation}>
              שיחה חדשה
            </Button>
          )}
          <Button
            size="xs"
            square
            variant="secondary"
            icon="chevronRight"
            onClick={onToggle}
            title="כווץ את הפאנל"
            aria-label="כווץ את הפאנל"
          />
        </div>
      </div>

      <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4.5">
        {history.length === 0 && (
          <div className="flex flex-col gap-2.5">
            <div className="text-xs text-ink-faint">אפשר לכתוב בקשה חופשית, או לבחור דוגמה:</div>
            {Object.entries(groupedActions).map(([label, group]) => (
              <div key={label}>
                <div className="mb-1 text-2xs font-bold uppercase tracking-wide text-ink-faint">{label}</div>
                {/* Staggered entrance — the chips arrive in sequence rather
                    than as one static block. Cheap, and it's the difference
                    between the panel feeling alive and feeling printed. */}
                <div className="flex flex-wrap gap-1.5">
                  {group.flatMap((a) => a.examples).map((ex, i) => (
                    <button
                      key={i}
                      onClick={() => handleSend(ex)}
                      className="rounded-full border border-border bg-surface-raised px-3 py-1.5 text-xs text-ink-muted shadow-xs hover:border-primary hover:bg-primary-subtle hover:text-primary active:scale-[0.97]"
                      style={
                        reduceMotion
                          ? undefined
                          : { animation: `chip-in 220ms var(--ease-standard) ${i * 35}ms both` }
                      }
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
            <div
              key={i}
              className="max-w-[88%] self-end rounded-xl rounded-tl-sm bg-primary px-3.5 py-2.5 text-sm leading-relaxed text-white shadow-xs"
              style={reduceMotion ? undefined : { animation: 'chip-in 200ms var(--ease-standard)' }}
            >
              {m.text}
            </div>
          ) : (
            <div
              key={i}
              className="max-w-[92%] self-start rounded-xl rounded-tr-sm border border-border bg-surface-raised px-3.5 py-2.5 text-sm leading-relaxed shadow-xs"
              style={reduceMotion ? undefined : { animation: 'chip-in 200ms var(--ease-standard)' }}
            >
              {m.text}
            </div>
          )
        )}
        {/* Never leave a wait state bare — the two beats (routing, then
            drafting) each get a live pulsing indicator rather than static
            text, so the latency reads as work. */}
        {stage && (
          <div className="flex items-center gap-2 self-start rounded-xl rounded-tr-sm border border-border bg-surface-raised px-3.5 py-2.5 shadow-xs">
            <span className="flex gap-1">
              {[0, 1, 2].map((d) => (
                <span
                  key={d}
                  className="h-1.5 w-1.5 rounded-full bg-ink-faint"
                  style={
                    reduceMotion
                      ? undefined
                      : { animation: `typing-dot 1.1s ease-in-out ${d * 160}ms infinite` }
                  }
                />
              ))}
            </span>
            <span className="text-xs text-ink-subtle">
              {stage === 'routing' ? 'מנתח את הבקשה…' : 'מנסח את השינוי…'}
            </span>
          </div>
        )}

        {proposal && (
          <div
            className={`overflow-hidden rounded-xl border ${reduceMotion ? '' : 'animate-[suggestion-in_180ms_ease-out]'}`}
            style={{ borderColor: SUGGESTION_COLOR }}
          >
            <button
              onClick={() => onJumpToSection(proposal.section)}
              className="flex w-full items-center justify-between gap-2 px-3.5 py-2 text-right text-2xs font-bold text-ink hover:brightness-[0.97]"
              style={{ background: SUGGESTION_BG }}
            >
              <span>משפיע על: {proposal.label}</span>
              <Icon name="chevronLeft" className="h-3.5 w-3.5" />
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

      <div className="flex shrink-0 items-end gap-2 border-t border-border bg-surface-raised p-3.5">
        <Textarea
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
          className="min-h-10 max-h-40 flex-1 overflow-y-auto"
        />
        <button
          type="button"
          onClick={() => handleSend()}
          disabled={!!stage || !input.trim()}
          aria-label="שלח"
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary text-white shadow-xs hover:bg-primary-hover active:scale-[0.95] disabled:opacity-40 disabled:active:scale-100"
        >
          <Icon name="send" className="h-4.5 w-4.5" />
        </button>
      </div>
        </div>
      )}
    </div>
  )
}
