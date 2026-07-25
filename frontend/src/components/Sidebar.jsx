export default function Sidebar({ activeSection, onSelect, navItems }) {
  return (
    <div className="flex w-56 shrink-0 flex-col gap-1 overflow-y-auto bg-[#033555] p-3">
      <div className="px-2.5 pb-2 text-[11px] font-bold tracking-wide text-[#8FB7D6]">
        תפריט ניהול
      </div>
      {navItems.map((item) => {
        const active = item.id === activeSection
        return (
          <button
            key={item.id}
            onClick={() => onSelect(item.id)}
            className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2.5 text-right text-sm font-semibold transition-colors ${
              active ? 'bg-white/10 text-[#21C2F8]' : 'text-[#C7DDEE] hover:bg-white/5'
            }`}
          >
            <span
              className="h-2 w-2 shrink-0 rounded-full"
              style={{ background: item.color }}
            />
            <span>{item.label}</span>
          </button>
        )
      })}
    </div>
  )
}
