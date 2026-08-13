import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import Button from './Button'

// The app's one dialog (ClearWeekDialog) had no focus trap, no Escape
// handler, no role/aria-modal, and no way for anything else to reuse it.
// This adds all four and makes it shared.

export default function Dialog({ title, description, onCancel, children, footer }) {
  const panelRef = useRef(null)
  const restoreRef = useRef(null)

  useEffect(() => {
    restoreRef.current = document.activeElement

    // Focus the first control inside rather than the panel itself, so a
    // keyboard user lands on something actionable.
    const focusables = panelRef.current?.querySelectorAll(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
    )
    focusables?.[0]?.focus()

    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault()
        onCancel?.()
        return
      }
      if (e.key !== 'Tab') return

      // Trap: wrap focus at both ends of the panel's own tab order.
      const items = panelRef.current?.querySelectorAll(
        'button:not([disabled]), [href], input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])'
      )
      if (!items?.length) return
      const first = items[0]
      const last = items[items.length - 1]
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault()
        first.focus()
      }
    }

    window.addEventListener('keydown', onKeyDown, true)
    return () => {
      window.removeEventListener('keydown', onKeyDown, true)
      restoreRef.current?.focus?.()
    }
  }, [onCancel])

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-ink/45 px-4 backdrop-blur-[2px]"
      style={{ animation: 'dialog-scrim-in 160ms var(--ease-out)' }}
      onMouseDown={(e) => e.target === e.currentTarget && onCancel?.()}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="w-full max-w-sm rounded-xl border border-border bg-surface-raised p-5 shadow-lg"
        style={{ animation: 'dialog-panel-in 200ms var(--ease-standard)' }}
      >
        <div className="mb-1.5 text-base font-extrabold text-ink">{title}</div>
        {description && <p className="m-0 mb-4 text-sm text-ink-muted">{description}</p>}
        {children}
        <div className="mt-5 flex justify-end gap-2">
          {footer ?? (
            <Button size="md" variant="secondary" onClick={onCancel}>
              ביטול
            </Button>
          )}
        </div>
      </div>
    </div>,
    document.body
  )
}
