import { useEffect, useRef, useState } from 'react'
import Button from './Button'

// The two-step "מחק" → "בטוח?" delete affordance. It existed twice, as
// near-verbatim copies (KnowledgeBase's DeleteItemButton and Shifts'
// DeleteRuleButton), differing only in a title attribute.
//
// Additions over the originals: the confirm state auto-reverts after a few
// seconds (an armed delete button shouldn't stay armed indefinitely while
// the user does something else), and Escape disarms it.

// variant is the resting-state button (danger for a destructive action like
// delete); the confirm-step button darkens to a matching solid automatically
// unless a non-destructive variant needs its own (e.g. reopening isn't red).
const CONFIRM_VARIANT = { danger: 'dangerSolid', secondary: 'dark' }

export default function ConfirmButton({
  onConfirm,
  disabled,
  label = 'מחק',
  confirmLabel = 'בטוח?',
  size = 'xs',
  icon,
  title,
  variant = 'danger',
}) {
  const [confirming, setConfirming] = useState(false)
  const timerRef = useRef(null)

  useEffect(() => {
    if (!confirming) return
    timerRef.current = setTimeout(() => setConfirming(false), 4000)
    const onKeyDown = (e) => e.key === 'Escape' && setConfirming(false)
    window.addEventListener('keydown', onKeyDown)
    return () => {
      clearTimeout(timerRef.current)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [confirming])

  if (confirming) {
    return (
      <div className="flex shrink-0 items-center gap-1">
        <Button
          size={size}
          variant={CONFIRM_VARIANT[variant] || 'dark'}
          onClick={() => {
            setConfirming(false)
            onConfirm()
          }}
        >
          {confirmLabel}
        </Button>
        <Button size={size} variant="ghost" onClick={() => setConfirming(false)}>
          ביטול
        </Button>
      </div>
    )
  }

  // An icon with no text label becomes a square icon button (and needs its
  // own accessible name, since there's no visible text to read).
  const iconOnly = Boolean(icon) && !label
  return (
    <Button
      size={size}
      variant={variant}
      icon={icon}
      square={iconOnly}
      title={title}
      aria-label={iconOnly ? title || 'מחק' : undefined}
      disabled={disabled}
      onClick={() => setConfirming(true)}
    >
      {label}
    </Button>
  )
}
