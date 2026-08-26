import { useEffect, useState } from 'react'
import { PendingProposalProvider, prefersReducedMotion } from './PendingProposalContext'
import Header from './components/Header'
import Sidebar from './components/Sidebar'
import AgentPanel from './components/AgentPanel'
import KnowledgeBase from './components/sections/KnowledgeBase'
import Complaints from './components/sections/Complaints'
import Referrals from './components/sections/Referrals'
import MonthlyHours from './components/sections/MonthlyHours'
import SpecialInstructions from './components/sections/SpecialInstructions'
import Shifts from './components/sections/Shifts'
import { navItems } from './data/dashboardData'
import { prefetchCurrentMonthComplaints } from './complaintsPrefetch'

const sections = {
  kb: KnowledgeBase,
  complaints: Complaints,
  referrals: Referrals,
  hours: MonthlyHours,
  special: SpecialInstructions,
  shifts: Shifts,
}

// Sections that own their internal scrolling (a pinned header above a
// scrolling table) get a bounded, non-scrolling pane instead of the default
// "whole section scrolls the pane" behavior — see MonthlyHours.jsx.
const SELF_SCROLLING = new Set(['hours'])

export default function Dashboard() {
  const [activeSection, setActiveSection] = useState('kb')
  const [agentOpen, setAgentOpen] = useState(true)
  const [dataVersion, setDataVersion] = useState(0)
  // Owned here (not inside AgentPanel) because PendingProposalProvider —
  // the parent of AgentPanel — needs it too, for approve/reject calls.
  const [agentSessionId, setAgentSessionId] = useState(null)

  const ActiveSection = sections[activeSection]
  const fillsPane = SELF_SCROLLING.has(activeSection)

  // Starts loading פניות ציבור's current month the moment the app opens —
  // regardless of which tab is active — so it's already in flight (often
  // already resolved) by the time staff click into that tab, instead of
  // only starting once Complaints.jsx itself mounts (see complaintsPrefetch.js).
  useEffect(() => {
    prefetchCurrentMonthComplaints().catch(() => {})
  }, [])

  function handleApplied(section) {
    if (section) setActiveSection(section)
    setDataVersion((v) => v + 1)
  }

  // Direct (non-gated) agent writes apply instantly with no approval step,
  // so unlike handleApplied above this never jumps tabs — only refreshes
  // when a touched section is the one already open, otherwise a background
  // roster/schedule/color edit would yank the staff member's screen away
  // from whatever they were actually looking at.
  function handleAgentApplied(sections) {
    if (sections?.includes(activeSection)) setDataVersion((v) => v + 1)
  }

  return (
    <PendingProposalProvider sessionId={agentSessionId} onApplied={handleApplied}>
      <div
        dir="rtl"
        className="flex h-svh flex-col overflow-hidden bg-surface text-ink"
      >
        <Header />
        <div className="flex flex-1 flex-row overflow-hidden">
          <Sidebar activeSection={activeSection} onSelect={setActiveSection} navItems={navItems} />
          <AgentPanel
            open={agentOpen}
            onToggle={() => setAgentOpen((v) => !v)}
            onJumpToSection={setActiveSection}
            sessionId={agentSessionId}
            onSessionId={setAgentSessionId}
            onAgentApplied={handleAgentApplied}
          />
          <div
            className={`flex-1 ps-4 pe-8 pt-7 ${
              fillsPane ? 'flex min-h-0 flex-col overflow-hidden pb-6' : 'overflow-y-auto pb-10'
            }`}
          >
            <div
              key={`${activeSection}-${dataVersion}`}
              className={`${prefersReducedMotion() ? '' : 'animate-[section-in_180ms_ease-out]'} ${
                fillsPane ? 'flex min-h-0 flex-1 flex-col' : ''
              }`}
            >
              <ActiveSection />
            </div>
          </div>
        </div>
      </div>
    </PendingProposalProvider>
  )
}
