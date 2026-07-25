import { useState } from 'react'
import { agentScenarios } from '../data/dashboardData'

export default function AgentPanel({ open, onToggle, onJumpToSection }) {
  const [scenarioKey, setScenarioKey] = useState('special_instruction')
  const [status, setStatus] = useState({}) // scenarioKey -> 'confirmed' | 'cancelled'
  const scenario = agentScenarios[scenarioKey]
  const scenarioStatus = status[scenarioKey] ?? null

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
        {/* dev-only scenario switcher, not part of the real design */}
        <div className="flex gap-1.5 text-[11px]">
          {Object.keys(agentScenarios).map((key) => (
            <button
              key={key}
              onClick={() => setScenarioKey(key)}
              className={`rounded-full border px-2 py-1 ${
                key === scenarioKey
                  ? 'border-[#21C2F8] bg-[#21C2F8]/10 text-[#033555]'
                  : 'border-[#DFEBFA] text-[#5b7b8f]'
              }`}
            >
              דוגמה {Object.keys(agentScenarios).indexOf(key) + 1}
            </button>
          ))}
        </div>

        <div className="max-w-[88%] self-end rounded-xl rounded-tl-sm bg-[#DFEBFA] px-3.5 py-2.5 text-[13.5px] leading-relaxed">
          {scenario.staffMsg}
        </div>
        <div className="max-w-[92%] self-start rounded-xl rounded-tr-sm border border-[#DFEBFA] bg-white px-3.5 py-2.5 text-[13.5px] leading-relaxed">
          {scenario.agentMsg}
        </div>

        <div className="overflow-hidden rounded-xl border border-[#21C2F8] bg-white">
          <button
            onClick={() => onJumpToSection(scenario.target)}
            className="block w-full bg-[#DFEBFA] px-3.5 py-2 text-right text-[11.5px] font-bold text-[#033555] hover:bg-[#c9e0f6]"
          >
            משפיע על: {scenario.targetLabel} ‹
          </button>
          <div className="flex flex-col gap-2 p-3.5">
            <div>
              <div className="mb-0.5 text-[10.5px] font-bold text-[#3E87B7]">לפני</div>
              <div className="text-[13px] text-[#5b7b8f]">{scenario.before}</div>
            </div>
            <div>
              <div className="mb-0.5 text-[10.5px] font-bold text-[#3E87B7]">אחרי</div>
              <div className="text-[13px] font-bold text-[#033555]">{scenario.after}</div>
            </div>

            {scenarioStatus === null && (
              <div className="mt-1.5 flex gap-2">
                <button
                  onClick={() => setStatus((s) => ({ ...s, [scenarioKey]: 'confirmed' }))}
                  className="flex-1 rounded-lg bg-[#21C2F8] py-2.5 text-[13px] font-bold text-[#033555] hover:bg-[#0fb3ea]"
                >
                  אישור ועדכון
                </button>
                <button
                  onClick={() => setStatus((s) => ({ ...s, [scenarioKey]: 'cancelled' }))}
                  className="flex-1 rounded-lg border border-[#DFEBFA] bg-white py-2.5 text-[13px] font-bold text-[#033555] hover:bg-[#F5FAFE]"
                >
                  ביטול
                </button>
              </div>
            )}
            {scenarioStatus === 'confirmed' && (
              <div className="mt-1 text-[12.5px] font-bold text-[#1f8a44]">✓ העדכון בוצע במאגר</div>
            )}
            {scenarioStatus === 'cancelled' && (
              <div className="mt-1 text-[12.5px] font-bold text-[#8a5b1f]">השינוי בוטל, לא נשמר</div>
            )}
          </div>
        </div>
      </div>

      <div className="flex shrink-0 gap-2 border-t border-[#DFEBFA] p-3.5">
        <input
          type="text"
          placeholder="כתבו בקשה, למשל: עדכן שעות בריכה ליום שישי ל-8-17"
          className="h-10 flex-1 rounded-lg border border-[#DFEBFA] bg-white px-3 text-[13px] text-[#033555] outline-none"
        />
        <button className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[#033555] text-white hover:bg-[#0a4a70]">
          ←
        </button>
      </div>
    </div>
  )
}
