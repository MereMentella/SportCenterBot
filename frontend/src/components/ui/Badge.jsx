import Icon from './Icon'

// Status pill. Was three different paddings for the same element across
// Complaints / SpecialInstructions / MonthlyHours / KnowledgeBase.

const TONES = {
  neutral: 'bg-surface-sunken text-ink-subtle',
  primary: 'bg-primary-subtle text-primary',
  success: 'bg-success-bg text-success',
  danger: 'bg-danger-bg text-danger',
  warning: 'bg-warning-bg text-warning',
  dirty: 'bg-dirty-bg text-dirty',
  suggestion: 'bg-suggestion-bg text-suggestion',
  solid: 'bg-primary text-white',
}

export default function Badge({ tone = 'neutral', icon, className = '', children }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-2xs font-bold whitespace-nowrap ${TONES[tone]} ${className}`}
    >
      {icon && <Icon name={icon} className="h-3 w-3" />}
      {children}
    </span>
  )
}
