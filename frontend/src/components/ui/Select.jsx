import Icon from './Icon'

// Native <select>. There was no select anywhere in the app before this — every
// prior "pick one of a few options" need was solved with buttons or tabs. The
// Complaints month/status filters are the first case that's genuinely an
// enumerated dropdown, so this exists rather than another one-off. Same
// BASE/SIZES shape as Input, so a toolbar mixing search + selects reads as
// one control family, not two.

const SIZES = {
  xs: 'h-7 pe-6 ps-2 text-2xs rounded-md',
  sm: 'h-8 pe-7 ps-2.5 text-xs rounded-lg',
  md: 'h-9.5 pe-8 ps-3 text-sm rounded-lg',
}

const ARROW_SIZE = { xs: 'h-3 w-3', sm: 'h-3.5 w-3.5', md: 'h-4 w-4' }

const BASE =
  'appearance-none border border-border bg-surface-raised text-ink ' +
  'transition-[border-color,box-shadow] duration-150 cursor-pointer ' +
  'hover:border-ink-faint ' +
  'focus:border-primary focus:shadow-focus focus:outline-none focus-visible:outline-none ' +
  'disabled:cursor-not-allowed disabled:bg-surface disabled:text-ink-faint'

// fullWidth is a real prop, not a className string to fight over — width
// utilities on both the wrapper (inline-block vs block) and the <select>
// itself (w-auto vs w-full) are equal-specificity Tailwind classes, so
// appending "w-full" via `className` would have an unpredictable chance of
// losing to this component's own default depending on generated CSS order.
export default function Select({ size = 'md', fullWidth = false, className = '', children, ...props }) {
  return (
    <div className={`relative ${fullWidth ? 'block w-full' : 'inline-block'}`}>
      <select {...props} className={`${BASE} ${fullWidth ? 'w-full' : 'w-auto'} ${SIZES[size]} ${className}`}>
        {children}
      </select>
      {/* Custom arrow over the native one (appearance-none above removes it) —
          end-3, not a fixed side, so it sits correctly in this app's RTL. */}
      <Icon
        name="chevronDown"
        className={`pointer-events-none absolute end-2.5 top-1/2 -translate-y-1/2 text-ink-faint ${ARROW_SIZE[size]}`}
      />
    </div>
  )
}
