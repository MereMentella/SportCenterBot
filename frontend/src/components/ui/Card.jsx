// Card surface. Previously the same card shape was retyped at 6+ call sites
// with drifting padding (p-4/p-3.5/p-5), border widths (1px vs an ad hoc
// 1.5px on notices only) and a 4%-alpha shadow that was effectively
// invisible — so "cards" read as flat outlined boxes.

const PADDING = { none: '', sm: 'p-3.5', md: 'p-4', lg: 'p-5' }

export default function Card({
  padding = 'lg',
  interactive = false,
  accent = null, // 'primary' | 'danger' | 'suggestion' | 'dirty'
  className = '',
  children,
  ...props
}) {
  const accentRing = {
    primary: 'border-primary',
    danger: 'border-danger-border',
    suggestion: 'border-suggestion-border',
    dirty: 'border-dirty-border',
  }[accent]

  return (
    <div
      {...props}
      className={`rounded-xl border bg-surface-raised shadow-sm
        ${accentRing || 'border-border'}
        ${interactive ? 'transition-[border-color,box-shadow] duration-200 hover:border-ink-faint hover:shadow-md' : ''}
        ${PADDING[padding]} ${className}`}
    >
      {children}
    </div>
  )
}
