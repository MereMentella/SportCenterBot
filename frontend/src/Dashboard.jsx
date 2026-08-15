import { useState } from 'react'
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

const sections = {
  kb: KnowledgeBase,
  complaints: Complaints,
  referrals: Referrals,
  hours: MonthlyHours,
  special: SpecialInstructions,
  shifts: Shifts,
}

export default function Dashboard() {
  const [activeSection, setActiveSection] = useState('kb')
  const [agentOpen, setAgentOpen] = useState(true)
  const [dataVersion, setDataVersion] = useState(0)
  // Owned here (not inside AgentPanel) because PendingProposalProvider —
  // the parent of AgentPanel — needs it too, for approve/reject calls.
  const [agentSessionId, setAgentSessionId] = useState(null)

  const ActiveSection = sections[activeSection]

  function handleApplied(section) {
    if (section) setActiveSection(section)
    setDataVersion((v) => v + 1)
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
          />
          <div className="flex-1 overflow-y-auto px-8 pb-10 pt-7">
            <div
              key={`${activeSection}-${dataVersion}`}
              className={prefersReducedMotion() ? '' : 'animate-[section-in_180ms_ease-out]'}
            >
              <ActiveSection />
            </div>
          </div>
        </div>
      </div>
    </PendingProposalProvider>
  )
}
