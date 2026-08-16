import { forwardRef, useEffect, useRef } from 'react'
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

const TEXTAREA_TEXT_SIZE = { xs: 'text-2xs', sm: 'text-xs', md: 'text-sm' }

// Grows with its content instead of clipping or scrolling internally — any
// box that can realistically hold more than a line or two must show all of
// it, not hide it behind a scrollbar the user has to discover (standing
// rule, 2026-08-16, caught on the weekly-defaults רחצה נפרדת field silently
// truncating a two-entry value). `field-sizing: content` would do this in
// pure CSS but isn't universally supported yet, so this resizes on every
// value change instead — the same effect, works everywhere. `maxHeight`
// (px) caps growth for a box that sits somewhere space-constrained (a
// docked chat input) — omit it for a field that should just keep growing.
// forwardRef so a caller that needs the raw node (AgentPanel resets height
// on send) still gets a real DOM ref, not this component's own internal one.
export const Textarea = forwardRef(function Textarea(
  { className = '', size = 'md', value, maxHeight, ...props },
  forwardedRef
) {
  const innerRef = useRef(null)
  useEffect(() => {
    const el = innerRef.current
    if (!el) return
    el.style.height = 'auto'
    const next = maxHeight ? Math.min(el.scrollHeight, maxHeight) : el.scrollHeight
    el.style.height = `${next}px`
  }, [value, maxHeight])
  return (
    <textarea
      ref={(node) => {
        innerRef.current = node
        if (typeof forwardedRef === 'function') forwardedRef(node)
        else if (forwardedRef) forwardedRef.current = node
      }}
      value={value}
      {...props}
      className={`${BASE} resize-none rounded-lg px-3 py-2 leading-relaxed ${TEXTAREA_TEXT_SIZE[size]} ${
        maxHeight ? '' : 'overflow-hidden'
      } ${className}`}
    />
  )
})
