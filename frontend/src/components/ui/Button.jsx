import Icon from './Icon'

// One button. The app previously had 9 distinct treatments spread across 25
// different padding combinations doing the same jobs, with contrast bugs and
// hover/disabled states that existed on some call sites and not others.
// Everything routes through here now, so a variant is fixed in one place.

const VARIANTS = {
  primary:
    'bg-primary text-white shadow-xs hover:bg-primary-hover active:bg-primary-active disabled:bg-primary disabled:opacity-40',
  dark:
    'bg-ink text-white shadow-xs hover:bg-ink-hover disabled:opacity-40',
  secondary:
    'border border-border bg-surface-raised text-ink-muted shadow-xs hover:bg-surface hover:text-ink hover:border-ink-faint disabled:opacity-40 disabled:hover:bg-surface-raised',
  ghost:
    'text-ink-subtle hover:bg-surface hover:text-ink disabled:opacity-40',
  danger:
    'border border-danger-border bg-surface-raised text-danger hover:bg-danger-bg hover:border-danger disabled:opacity-40 disabled:hover:bg-surface-raised',
  dangerSolid:
    'bg-danger text-white shadow-xs hover:bg-danger-hover disabled:opacity-40',
  // Complaints' "mark handled" triage button predates this component and
  // hand-rolled bg-success directly on a raw <button> rather than fighting
  // the cascade with a className override — this is that treatment, made a
  // real variant so it's reusable and consistent with dangerSolid's shape.
  successSolid:
    'bg-success text-white shadow-xs hover:bg-success-hover disabled:opacity-40',
  dashed:
    'border border-dashed border-border text-ink-subtle hover:border-primary hover:text-primary hover:bg-primary-subtle disabled:opacity-40',
}

const SIZES = {
  xs: 'h-7 gap-1 px-2.5 text-2xs rounded-md',
  sm: 'h-8 gap-1.5 px-3 text-xs rounded-lg',
  md: 'h-9.5 gap-2 px-4 text-sm rounded-lg',
  lg: 'h-11 gap-2 px-5 text-sm rounded-lg',
}

const ICON_SIZES = { xs: 'h-3.5 w-3.5', sm: 'h-4 w-4', md: 'h-4.5 w-4.5', lg: 'h-5 w-5' }
const SQUARE = { xs: 'w-7 px-0', sm: 'w-8 px-0', md: 'w-9.5 px-0', lg: 'w-11 px-0' }

export default function Button({
  variant = 'secondary',
  size = 'sm',
  icon,
  iconEnd,
  square = false,
  className = '',
  children,
  ...props
}) {
  return (
    <button
      type="button"
      {...props}
      className={`inline-flex shrink-0 items-center justify-center font-bold whitespace-nowrap select-none
        active:scale-[0.97] disabled:cursor-not-allowed disabled:active:scale-100
        ${VARIANTS[variant]} ${SIZES[size]} ${square ? SQUARE[size] : ''} ${className}`}
    >
      {icon && <Icon name={icon} className={ICON_SIZES[size]} />}
      {children}
      {iconEnd && <Icon name={iconEnd} className={ICON_SIZES[size]} />}
    </button>
  )
}
