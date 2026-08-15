import Icon from './ui/Icon'

export default function Sidebar({ activeSection, onSelect, navItems }) {
  return (
    <div className="flex w-56 shrink-0 flex-col gap-0.5 overflow-y-auto bg-sidebar-bg p-3">
      <div className="px-2.5 pb-2 text-2xs font-bold tracking-wide text-sidebar-text/55">
        תפריט ניהול
      </div>
      {navItems.map((item) => {
        const active = item.id === activeSection
        return (
          <button
            key={item.id}
            onClick={() => onSelect(item.id)}
            aria-current={active ? 'page' : undefined}
            className={`group relative flex w-full items-center gap-2.5 rounded-lg px-3 py-2.5 text-right text-sm font-semibold ${
              active
                ? 'bg-white/[0.09] text-white'
                : 'text-sidebar-text hover:bg-white/[0.05] hover:text-white'
            }`}
          >
            {/* Active marker on the inline-start edge — reads as "you are
                here" without needing a second colour in the rail. */}
            <span
              className="absolute inset-y-1.5 start-0 w-0.5 rounded-full bg-primary-tint transition-transform duration-200"
              style={{ transform: active ? 'scaleY(1)' : 'scaleY(0)' }}
            />
            <Icon
              name={item.icon}
              className={`h-4.5 w-4.5 transition-colors ${
                active ? 'text-primary-tint' : 'text-sidebar-text/70 group-hover:text-sidebar-text'
              }`}
            />
            <span>{item.label}</span>
          </button>
        )
      })}
    </div>
  )
}
