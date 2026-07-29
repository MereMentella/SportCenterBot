import { createContext, useContext, useState } from 'react'
import { applyAgentProposal } from './api'

const PendingProposalContext = createContext(null)

// Holds at most one agent proposal at a time — the panel sets it, the
// section whose `anchor` matches renders it in place with approve/reject
// controls, Dashboard clears the sidebar's "affects: X" summary once it
// resolves. Deliberately not richer than this: only one change is ever
// pending review at once, mirroring how the panel itself only lets you
// send one request at a time.
export function PendingProposalProvider({ onApplied, children }) {
  const [proposal, setProposal] = useState(null)
  const [status, setStatus] = useState(null) // null | 'applying' | 'applied' | 'error'
  const [error, setError] = useState(null)

  function propose(newProposal) {
    setProposal(newProposal)
    setStatus(null)
    setError(null)
  }

  async function approve() {
    if (!proposal) return
    setStatus('applying')
    setError(null)
    try {
      await applyAgentProposal(proposal.proposal_id)
      setStatus('applied')
      const section = proposal.section
      // Briefly show "applied" at the anchor before the suggestion styling
      // resolves into the real, refetched value.
      setTimeout(() => {
        setProposal(null)
        setStatus(null)
        onApplied?.(section)
      }, 600)
    } catch (e) {
      setError(e.message)
      setStatus('error')
    }
  }

  function reject() {
    setProposal(null)
    setStatus(null)
    setError(null)
  }

  return (
    <PendingProposalContext.Provider value={{ proposal, status, error, propose, approve, reject }}>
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
