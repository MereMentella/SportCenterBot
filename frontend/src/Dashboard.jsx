import { useState } from 'react'
import { RoleProvider } from './RoleContext'
import Header from './components/Header'
import Sidebar from './components/Sidebar'
import AgentPanel from './components/AgentPanel'
import KnowledgeBase from './components/sections/KnowledgeBase'
import Complaints from './components/sections/Complaints'
import Referrals from './components/sections/Referrals'
import MonthlyHours from './components/sections/MonthlyHours'
import SpecialInstructions from './components/sections/SpecialInstructions'
import { navItems } from './data/dashboardData'

const sections = {
  kb: KnowledgeBase,
  complaints: Complaints,
  referrals: Referrals,
  hours: MonthlyHours,
  special: SpecialInstructions,
}

export default function Dashboard() {
  const [activeSection, setActiveSection] = useState('kb')
  const [agentOpen, setAgentOpen] = useState(true)

  const ActiveSection = sections[activeSection]

  return (
    <RoleProvider>
      <div
        dir="rtl"
        className="flex h-svh flex-col overflow-hidden bg-white text-[#033555]"
      >
        <Header />
        <div className="flex flex-1 flex-row overflow-hidden">
          <Sidebar activeSection={activeSection} onSelect={setActiveSection} navItems={navItems} />
          <AgentPanel
            open={agentOpen}
            onToggle={() => setAgentOpen((v) => !v)}
            onJumpToSection={setActiveSection}
          />
          <div className="flex-1 overflow-y-auto px-8 pb-10 pt-7">
            <ActiveSection />
          </div>
        </div>
      </div>
    </RoleProvider>
  )
}
