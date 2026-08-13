import Icon from './Icon'

// Text inputs. The app had two mutually-exclusive conventions running side by
// side — one with a background + a focus border-colour change (which stacked
// with the global focus ring for a doubled treatment), one with neither, so
// ~17 fields lit up on focus and ~10 didn't. This is the single treatment:
// a soft focus ring bloom (shadow-focus) plus a border colour shift.

const SIZES = {
  xs: 'h-7 px-2 text-2xs rounded-md',
  sm: 'h-8 px-2.5 text-xs rounded-lg',
  md: 'h-9.5 px-3 text-sm rounded-lg',
}

const BASE =
  'w-full border border-border bg-surface-raised text-ink placeholder:text-ink-faint ' +
  'transition-[border-color,box-shadow] duration-150 ' +
  'hover:border-ink-faint ' +
  'focus:border-primary focus:shadow-focus focus:outline-none focus-visible:outline-none ' +
  'disabled:cursor-not-allowed disabled:bg-surface disabled:text-ink-faint'

export default function Input({ size = 'md', icon, className = '', ...props }) {
  if (icon) {
    return (
      <div className="relative w-full">
        <Icon
          name={icon}
          className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint"
        />
        <input {...props} className={`${BASE} ${SIZES[size]} ps-9 ${className}`} />
      </div>
    )
  }
  return <input {...props} className={`${BASE} ${SIZES[size]} ${className}`} />
}

export function Textarea({ className = '', ...props }) {
  return (
    <textarea
      {...props}
      className={`${BASE} resize-none rounded-lg px-3 py-2.5 text-sm leading-relaxed ${className}`}
    />
  )
}
