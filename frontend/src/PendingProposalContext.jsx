import { createContext, useContext, useState } from 'react'
import { applyAgentProposal, rejectAgentProposal } from './api'

const PendingProposalContext = createContext(null)

// Holds a FIFO queue of agent proposals — the tool-calling agent can act on
// several things in one message (e.g. "update the price and post a notice"),
// each gated write producing its own proposal. Reviewed one at a time:
// `proposal` is always the head of the queue, so every section's anchor
// matching stays exactly as it was when only one proposal ever existed —
// approving or rejecting the head just reveals the next one, if any.
//
// sessionId (owned by Dashboard, shared with AgentPanel) rides along on
// approve/reject so the backend's session state stays in sync with what the
// staff member actually did with the proposal on screen — reject in
// particular targets the backend's own head-of-queue (see agent.py).
export function PendingProposalProvider({ sessionId, onApplied, children }) {
  const [queue, setQueue] = useState([])
  const [status, setStatus] = useState(null) // null | 'applying' | 'applied' | 'error'
  const [error, setError] = useState(null)

  const proposal = queue[0] ?? null

  function enqueue(newProposals) {
    if (!newProposals || newProposals.length === 0) return
    setQueue((q) => [...q, ...newProposals])
    setStatus(null)
    setError(null)
  }

  async function approve() {
    if (!proposal) return
    setStatus('applying')
    setError(null)
    try {
      await applyAgentProposal(proposal.proposal_id, sessionId)
      setStatus('applied')
      const section = proposal.section
      // Briefly show "applied" at the anchor before the suggestion styling
      // resolves into the real, refetched value.
      setTimeout(() => {
        setQueue((q) => q.slice(1))
        setStatus(null)
        onApplied?.(section)
      }, 600)
    } catch (e) {
      setError(e.message)
      setStatus('error')
    }
  }

  function reject() {
    setQueue((q) => q.slice(1))
    setStatus(null)
    setError(null)
    // Tells the backend to reject its own head-of-queue proposal so the
    // conversation stays in sync — fire-and-forget, a failed reject call
    // shouldn't block the staff member from continuing.
    if (sessionId) rejectAgentProposal(sessionId).catch(() => {})
  }

  // Local-only reset for when the backend session was already cleared
  // elsewhere (agent.reset()) — avoids a redundant reject() network call.
  function clear() {
    setQueue([])
    setStatus(null)
    setError(null)
  }

  return (
    <PendingProposalContext.Provider
      value={{ proposal, pendingCount: queue.length, propose: enqueue, approve, reject, clear }}
    >
      {children}
    </PendingProposalContext.Provider>
  )
}

export function usePendingProposal() {
  const ctx = useContext(PendingProposalContext)
  if (!ctx) throw new Error('usePendingProposal must be used within PendingProposalProvider')
  return ctx
}

export function prefersReducedMotion() {
  return typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

export function scrollToAnchor(el) {
  if (!el) return
  el.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'center' })
}
