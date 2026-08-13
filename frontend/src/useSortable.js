import { useCallback, useEffect, useRef } from 'react'
import { prefersReducedMotion } from './PendingProposalContext'

// Drag-to-reorder modelled on Android's RecyclerView + ItemTouchHelper:
// grabbing the card starts the drag immediately, the grabbed element is
// raised and tracks the pointer, the others slide out of the way live to
// open the gap, and releasing settles it into that gap.
//
// Built on pointer events, NOT the HTML5 drag-and-drop API. HTML5 DnD does
// not fire on touch at all, and on desktop it drags a frozen ghost image
// while the real element stays put — neither matches a phone. Pointer
// events give one code path for mouse, touch and pen.
//
// The DOM is never reordered mid-drag and rects are measured exactly once,
// at pick-up. All motion is CSS transforms driven from a rAF loop, so a
// drag causes zero React renders; the single state change is onCommit, on
// release. Re-rendering per hover is what made an earlier attempt janky.
//
// The whole card is the grab surface — there is no dedicated handle. A
// pointerdown that lands on a real control (input/textarea/button/...)
// bails out untouched, before any capture or threshold tracking, so typing
// and clicking are unaffected. Everything else on the card's own
// background starts the drag.

const ACTIVATE_PX = 4
const LIFT_MS = 140
const SHIFT_MS = 200
const SETTLE_MS = 220
const EASING = 'cubic-bezier(0.2, 0, 0, 1)'
const EDGE_PX = 72
const EDGE_SPEED = 18
const INTERACTIVE_SELECTOR = 'input, textarea, button, select, a, [contenteditable]'

function findScrollParent(el) {
  let node = el?.parentElement
  while (node) {
    const { overflowY } = getComputedStyle(node)
    if ((overflowY === 'auto' || overflowY === 'scroll') && node.scrollHeight > node.clientHeight) {
      return node
    }
    node = node.parentElement
  }
  return null
}

function orderWith(length, from, to) {
  const order = Array.from({ length }, (_, i) => i)
  order.splice(to, 0, order.splice(from, 1)[0])
  return order
}

// Slot the dragged element currently sits over. ItemTouchHelper picks the
// drop target by greatest overlap; nearest slot centre is the practical
// equivalent and is stable frame to frame.
//
// `scrolled` stays here even though the live drag transform in step() no
// longer carries it: this function is a pure coordinate-space conversion
// over the FROZEN rects (recorded at pick-up, in "viewport-at-pick-up"
// space, i.e. content space shifted by scrollTop0), not a description of
// where the card is drawn. A point that is at viewport y *now* was at
// frozen-space y + scrolled — so the dragged card's live centre (viewport
// coords) needs + scrolled to compare against d.rects (frozen coords). The
// rule of thumb for this file: drop `scrolled` wherever a value is expressed
// in viewport coords for finger-following (step()'s live transform, the
// delete-settle transform in finish()); keep it wherever a value is
// converted into/compared against the frozen/content-space rects (here, and
// the reorder-settle transform in finish()).
function targetFor(d) {
  const scrolled = d.scroller ? d.scroller.scrollTop - d.scrollTop0 : 0
  const self = d.rects[d.index]
  const cx = self.left + (d.pointerX - d.x0) + self.width / 2
  const cy = self.top + (d.pointerY - d.y0) + scrolled + self.height / 2

  let best = d.index
  let bestDistance = Infinity
  d.rects.forEach((rect, i) => {
    const ox = rect.left + rect.width / 2 - cx
    const oy = rect.top + rect.height / 2 - cy
    const distance = d.column ? Math.abs(oy) : Math.hypot(ox, oy)
    if (distance < bestDistance) {
      bestDistance = distance
      best = i
    }
  })
  return best
}

// Takes an already-measured rect (step() needs the same rect to gate
// auto-scroll off — the hit test IS the upper bound of the auto-scroll
// band now, see step() — so it's read once per frame rather than twice)
// rather than measuring itself.
function pointInRect(rect, x, y) {
  return x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom
}

// Where every element must sit once `order` is applied, as a translation
// from its frozen starting rect. A single column accumulates heights, so a
// tall row (the tiered-price editor) displaces by its own height rather
// than a uniform guess; the 2-column card grid maps element -> slot rect,
// which also carries elements across columns.
function offsetsFor(rects, order) {
  const offsets = new Map()
  const column = rects.every((r) => Math.abs(r.left - rects[0].left) < 1)

  if (column) {
    const gap = rects.length > 1 ? Math.max(0, rects[1].top - rects[0].bottom) : 0
    let y = rects[0].top
    for (const index of order) {
      offsets.set(index, { dx: 0, dy: y - rects[index].top })
      y += rects[index].height + gap
    }
  } else {
    order.forEach((index, slot) => {
      offsets.set(index, {
        dx: rects[slot].left - rects[index].left,
        dy: rects[slot].top - rects[index].top,
      })
    })
  }
  return offsets
}

export function useSortable({ length, onCommit, onDelete, describe, disabled }) {
  const nodes = useRef(new Map())
  const refCallbacks = useRef(new Map())
  const drag = useRef(null)
  const commitRef = useRef(onCommit)
  commitRef.current = onCommit
  const deleteRef = useRef(onDelete)
  deleteRef.current = onDelete
  const describeRef = useRef(describe)
  describeRef.current = describe
  // Optional — only a caller that actually renders a delete-zone element
  // (KnowledgeBase.jsx's section-level drag, not its per-section item drag)
  // ever calls this, so every delete-zone code path below is a no-op
  // whenever it's unset. The registered node is the full-width hit-rect
  // wrapper (generous on purpose); the glow/pill/count are its children,
  // looked up once here so the per-frame code below never touches the DOM
  // outside a style/text write.
  const deleteZoneNode = useRef(null)
  const deleteZoneGlow = useRef(null)
  const deleteZonePill = useRef(null)
  const deleteZoneCount = useRef(null)
  const deleteZoneIdleText = useRef('')

  const register = useCallback((index) => {
    if (!refCallbacks.current.has(index)) {
      refCallbacks.current.set(index, (el) => {
        if (el) nodes.current.set(index, el)
        else nodes.current.delete(index)
      })
    }
    return refCallbacks.current.get(index)
  }, [])

  // Reads the zone's own JSX children as its idle-state text once, so
  // setOverDeleteZone/hideDeleteZone can restore it after overwriting with
  // the hover-state item count — the zone owns its idle copy, this hook
  // only ever swaps it out temporarily.
  const registerDeleteZone = useCallback((el) => {
    deleteZoneNode.current = el
    deleteZoneGlow.current = el ? el.querySelector('.delete-zone-glow') : null
    deleteZonePill.current = el ? el.querySelector('.delete-zone-pill') : null
    deleteZoneCount.current = el ? el.querySelector('.delete-zone-count') : null
    if (deleteZoneCount.current) deleteZoneIdleText.current = deleteZoneCount.current.textContent
  }, [])

  const clearStyles = useCallback((node) => {
    for (const prop of [
      'transition', 'transform', 'zIndex', 'boxShadow', 'position', 'background', 'borderRadius', 'willChange',
      'top', 'left', 'width', 'height', 'margin', 'boxSizing',
    ]) {
      node.style[prop] = ''
    }
  }, [])

  // A real in-flow placeholder occupying the vacated slot — NOT a decorative
  // absolutely-positioned overlay. The dragged card itself is lifted to
  // position:fixed in begin() (removing it from flow entirely, so it can
  // never grow the scroll container's scrollable-overflow region — see the
  // runaway-scrollHeight fix there), so something has to keep the grid/list
  // layout — and therefore every frozen rect the rest of this file computes
  // from — congruent with reality while it's gone. This element is that
  // something. Its cloned margins reproduce the dragged card's own spacing
  // exactly (gap in a column list, or the grid cell in the 2-col grid).
  //
  // Must run BEFORE begin() writes the lift's `margin: 0` onto the real
  // node — it reads the node's CURRENT computed margin via getComputedStyle
  // to clone it. Reordering this after the lift writes would zero the
  // placeholder's margin and shift every sibling below it.
  const createGhost = useCallback((d) => {
    const container = d.nodes[d.index].parentElement
    const node = d.nodes[d.index]
    const selfRect = d.rects[d.index]
    const computed = getComputedStyle(node)

    const ghost = document.createElement('div')
    ghost.style.boxSizing = 'border-box'
    ghost.style.width = `${selfRect.width}px`
    ghost.style.height = `${selfRect.height}px`
    ghost.style.marginTop = computed.marginTop
    ghost.style.marginRight = computed.marginRight
    ghost.style.marginBottom = computed.marginBottom
    ghost.style.marginLeft = computed.marginLeft
    ghost.style.background = 'var(--color-surface)'
    ghost.style.border = '1.5px dashed var(--color-border)'
    ghost.style.borderRadius = '10px'
    ghost.style.pointerEvents = 'none'
    container.insertBefore(ghost, node)
    d.ghost = ghost
  }, [])

  const updateGhost = useCallback((d) => {
    if (!d.ghost) return
    const { dx, dy } = offsetsFor(d.rects, orderWith(d.nodes.length, d.index, d.target)).get(d.index)
    d.ghost.style.transform = dx || dy ? `translate(${dx}px, ${dy}px)` : ''
  }, [])

  const removeGhost = useCallback((d) => {
    if (d.ghost) d.ghost.remove()
    d.ghost = null
  }, [])

  // Wrapper is fixed-positioned and permanently sized by CSS (see
  // KnowledgeBase.jsx) — it costs zero scroll height whether shown or not,
  // so reveal/hide only ever toggles opacity, never layout.
  const revealDeleteZone = useCallback((d) => {
    if (!d.deleteZone) return
    const reduce = prefersReducedMotion()
    d.deleteZone.style.transition = reduce ? 'none' : `opacity ${LIFT_MS}ms ${EASING}`
    d.deleteZone.style.opacity = '1'
  }, [])

  const hideDeleteZone = useCallback((d) => {
    if (!d.deleteZone) return
    const reduce = prefersReducedMotion()
    d.deleteZone.style.transition = reduce ? 'none' : `opacity ${LIFT_MS}ms ${EASING}`
    d.deleteZone.style.opacity = '0'
    if (d.deleteZoneGlow) d.deleteZoneGlow.style.opacity = '0'
    if (d.deleteZonePill) {
      d.deleteZonePill.style.background = ''
      d.deleteZonePill.style.borderColor = ''
      d.deleteZonePill.style.color = ''
      d.deleteZonePill.style.transform = ''
    }
    if (d.deleteZoneCount) d.deleteZoneCount.textContent = deleteZoneIdleText.current
  }, [])

  // Toggled only on state change (not every frame) so the transition runs
  // once, the same reasoning applyShift already follows for the reorder
  // shift. A soft glow bleeding up from the viewport edge, plus the pill
  // itself flipping to solid danger color — not a filled bar — per his
  // explicit rejection of the old full-width red rectangle. Swaps in
  // describe(index) — the hovered card's own "N items" count — into the
  // small label while over, restores the idle prompt otherwise; the hook
  // stays generic, KB owns the Hebrew wording via the describe callback and
  // the zone's own JSX children.
  const setOverDeleteZone = useCallback((d, over) => {
    d.overDeleteZone = over
    const reduce = prefersReducedMotion()
    if (d.deleteZoneGlow) {
      d.deleteZoneGlow.style.transition = reduce ? 'none' : `opacity 120ms ${EASING}`
      d.deleteZoneGlow.style.opacity = over ? '1' : '0'
    }
    if (d.deleteZonePill) {
      d.deleteZonePill.style.transition = reduce ? 'none' : `background 120ms ${EASING}, transform 120ms ${EASING}`
      d.deleteZonePill.style.background = over ? 'var(--color-danger)' : ''
      d.deleteZonePill.style.borderColor = over ? 'var(--color-danger)' : ''
      d.deleteZonePill.style.color = over ? '#fff' : ''
      d.deleteZonePill.style.transform = over ? 'scale(1.15)' : ''
    }
    if (d.deleteZoneCount) {
      d.deleteZoneCount.textContent = over && describeRef.current ? describeRef.current(d.index) : deleteZoneIdleText.current
    }
    if (d.ghost) d.ghost.style.opacity = over ? '0' : '1'
  }, [])

  // Lay the non-dragged elements out for the pending order. Only called
  // when the target slot actually changes, so the CSS transition runs once
  // per change rather than restarting every frame.
  const applyShift = useCallback((d) => {
    const offsets = offsetsFor(d.rects, orderWith(d.nodes.length, d.index, d.target))
    const reduce = prefersReducedMotion()
    d.nodes.forEach((node, i) => {
      if (i === d.index) return
      const { dx, dy } = offsets.get(i)
      node.style.transition = reduce ? 'none' : `transform ${SHIFT_MS}ms ${EASING}`
      node.style.transform = dx || dy ? `translate(${dx}px, ${dy}px)` : ''
    })
    updateGhost(d)
  }, [updateGhost])

  const finish = useCallback((commit) => {
    const d = drag.current
    if (!d) return
    // A release over the delete zone never reaches targetFor/reorder at
    // all — d.overDeleteZone was only ever set true by step() while commit
    // was still a live possibility, so gating on `commit` here too means
    // Escape/pointercancel (commit === false) can never delete, even if
    // the pointer happened to be over the zone when the drag was cancelled.
    const deleting = commit && d.overDeleteZone
    // Resolve the slot from the final pointer position rather than trusting
    // the last rendered frame — a fast drag can move and release inside a
    // single frame, and the drop must still land where it was let go.
    if (commit && !deleting) d.target = targetFor(d)
    drag.current = null
    cancelAnimationFrame(d.frame)
    window.removeEventListener('keydown', d.onKeyDown, true)
    document.body.style.userSelect = ''
    document.body.style.cursor = ''
    hideDeleteZone(d)
    // removeGhost(d) is NOT called here — it happens inside settle()/
    // settleDelete() below, in the same tick as clearStyles/commit. The
    // ghost is now a real in-flow placeholder holding the vacated slot open;
    // removing it here would collapse that slot immediately while the other
    // cards are still mid-flight on their applyShift transforms, jumping
    // every one of them for the rest of the settle animation.

    const from = d.index
    const node = d.nodes[from]

    if (deleting) {
      const settleDelete = () => {
        removeGhost(d)
        d.nodes.forEach(clearStyles)
        deleteRef.current(from)
      }
      if (prefersReducedMotion()) {
        settleDelete()
        return
      }
      // Shrink-and-fade in place — wherever the pointer released it, not
      // snapped back into the grid first — since it's not going back. The
      // card is position:fixed (see begin()), so its transform is already
      // pure viewport-space; no scroll correction needed here.
      node.style.transition = `transform ${SETTLE_MS}ms ${EASING}, opacity ${SETTLE_MS}ms ${EASING}`
      node.style.transform = `translate(${d.pointerX - d.x0}px, ${d.pointerY - d.y0}px) scale(0.85)`
      node.style.opacity = '0'
      setTimeout(settleDelete, SETTLE_MS)
      return
    }

    const to = commit ? d.target : d.index

    const settle = () => {
      removeGhost(d)
      d.nodes.forEach(clearStyles)
      if (to !== from) commitRef.current(from, to)
    }

    if (prefersReducedMotion()) {
      settle()
      return
    }

    // Glide from wherever the pointer left it into the slot it will occupy,
    // then swap the transforms for the real reorder in one go — the element
    // is already sitting exactly where React is about to render it, so the
    // handoff is invisible. The card's fixed layout position is the frozen
    // `self.top`/`self.left` from begin() (constant, independent of scroll),
    // while the target slot is expressed in frozen/content space — so the
    // gap between them is `dy - scrolled`, same shape as the live transform
    // in step() being un-scroll-corrected. (If the position:fixed lift in
    // begin() is ever reverted back to an in-flow card, this must become
    // `dy` — with the card still in flow its own layout position already
    // moves with scroll, so subtracting `scrolled` a second time here would
    // be wrong.)
    const { dx, dy } = offsetsFor(d.rects, orderWith(d.nodes.length, from, to)).get(from)
    const scrolled = d.scroller ? d.scroller.scrollTop - d.scrollTop0 : 0
    node.style.transition = `transform ${SETTLE_MS}ms ${EASING}, box-shadow ${SETTLE_MS}ms ${EASING}`
    node.style.transform = `translate(${dx}px, ${dy - scrolled}px)`
    node.style.boxShadow = ''
    setTimeout(settle, SETTLE_MS)
  }, [clearStyles, removeGhost, hideDeleteZone])

  const step = useCallback(() => {
    const d = drag.current
    if (!d) return

    // Measured once per frame and shared below (not inside a separate
    // hit-test helper) since the hit test now GATES auto-scroll — see the
    // `!overZone` guard on the scroll block just below. `zoneActive` is only
    // a null/unmounted guard, not a visibility check: the zone wrapper
    // (KnowledgeBase.jsx) is permanently h-36 whether its opacity is 0 or 1.
    const zoneRect = d.deleteZone ? d.deleteZone.getBoundingClientRect() : null
    const zoneActive = zoneRect && zoneRect.height >= 4
    const overZone = zoneActive && pointInRect(zoneRect, d.pointerX, d.pointerY)

    // Auto-scroll is suppressed entirely while the pointer sits over the
    // delete zone — releasing there deletes, it should never keep scrolling
    // the list underneath. `bottomLimit` still clamps to the zone's top
    // (not just the scroller's own bottom) so a downward drag CAN still
    // auto-scroll to reach sections below the fold while the zone sits
    // fixed at the viewport bottom — the zone is `position:fixed`, so it's
    // never itself below the fold. Without the `!overZone` gate, the old
    // `pointerY > bottomLimit - EDGE_PX` condition has no upper bound and
    // fires for the whole zone too (the original bug: scrolling never
    // stopped once the card reached the trash). `!overZone` is exactly the
    // missing upper bound, and it leaves the no-zone (item-drag) path
    // byte-identical to before.
    if (d.scroller && !overZone) {
      const box = d.scroller.getBoundingClientRect()
      const bottomLimit = zoneActive ? Math.min(box.bottom, zoneRect.top) : box.bottom
      let delta = 0
      if (d.pointerY < box.top + EDGE_PX) {
        delta = -EDGE_SPEED * Math.min(1, (box.top + EDGE_PX - d.pointerY) / EDGE_PX)
      } else if (d.pointerY > bottomLimit - EDGE_PX) {
        delta = EDGE_SPEED * Math.min(1, (d.pointerY - (bottomLimit - EDGE_PX)) / EDGE_PX)
      }
      if (delta) d.scroller.scrollTop += delta
    }

    // The dragged card is position:fixed (see begin()) — its layout position
    // is the frozen viewport rect from pick-up, constant regardless of
    // scroll, so the pointer delta alone (no scroll correction) keeps it
    // under the finger. This is also what fixes the runaway-scrollHeight
    // bug: an in-flow, transformed descendant grows its scroll container's
    // scrollable-overflow region every frame it moves downward, and with
    // auto-scroll active that growth never stopped. Lifted out of flow, the
    // card can't contribute to that region at all.
    const dx = d.pointerX - d.x0
    const dy = d.pointerY - d.y0

    const node = d.nodes[d.index]
    node.style.transform = `translate(${dx}px, ${dy}px) scale(1.02)`

    if (overZone !== d.overDeleteZone) {
      setOverDeleteZone(d, overZone)
      // Snap back to "no reorder" the instant it enters the zone — the
      // list shouldn't keep suggesting a landing slot for a card that's
      // about to be deleted, not reordered.
      if (overZone && d.target !== d.index) {
        d.target = d.index
        applyShift(d)
      }
    }

    if (!overZone) {
      const best = targetFor(d)
      if (best !== d.target) {
        d.target = best
        applyShift(d)
      }
    }

    d.frame = requestAnimationFrame(step)
  }, [applyShift, setOverDeleteZone])

  const begin = useCallback((index, list, x0, y0) => {
    const rects = list.map((n) => n.getBoundingClientRect())
    const scroller = findScrollParent(list[0])
    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        finish(false)
      }
    }

    drag.current = {
      index,
      target: index,
      nodes: list,
      rects,
      column: rects.every((r) => Math.abs(r.left - rects[0].left) < 1),
      scroller,
      scrollTop0: scroller ? scroller.scrollTop : 0,
      x0,
      y0,
      pointerX: x0,
      pointerY: y0,
      frame: 0,
      onKeyDown,
      ghost: null,
      deleteZone: deleteZoneNode.current,
      deleteZoneGlow: deleteZoneGlow.current,
      deleteZonePill: deleteZonePill.current,
      deleteZoneCount: deleteZoneCount.current,
      overDeleteZone: false,
    }

    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'grabbing'
    window.addEventListener('keydown', onKeyDown, true)
    // createGhost MUST run before the lift's style writes below — it reads
    // the node's current computed margin via getComputedStyle to clone onto
    // the in-flow placeholder, and the lift zeroes that node's own margin.
    createGhost(drag.current)
    revealDeleteZone(drag.current)

    const node = list[index]
    const self = rects[index]
    // Lifted fully out of flow — position:fixed at the frozen viewport rect,
    // not position:relative — so this card can never contribute to any
    // ancestor's scrollable-overflow region no matter how far it's dragged
    // or how long auto-scroll runs (the runaway-scrollHeight fix; see the
    // comment on the transform write in step()). The vacated slot stays
    // occupied by the in-flow ghost placeholder created just above, so the
    // grid/list layout — and every rect frozen in `rects` — stays valid.
    node.style.position = 'fixed'
    node.style.top = `${self.top}px`
    node.style.left = `${self.left}px`
    node.style.width = `${self.width}px`
    node.style.height = `${self.height}px`
    node.style.margin = '0'
    node.style.boxSizing = 'border-box'
    node.style.zIndex = '30'
    node.style.willChange = 'transform'
    node.style.background = '#fff'
    node.style.borderRadius = '10px'
    // Transform is written every frame, so it must never be transitioned —
    // only the elevation animates as the element is picked up.
    node.style.transition = prefersReducedMotion() ? 'none' : `box-shadow ${LIFT_MS}ms ${EASING}`
    node.style.boxShadow = '0 8px 20px rgba(3, 53, 85, 0.18)'

    drag.current.frame = requestAnimationFrame(step)
  }, [createGhost, finish, revealDeleteZone, step])

  const dragProps = useCallback(
    (index) => {
      const ref = register(index)
      if (disabled) return { ref, style: { touchAction: 'none' } }
      return {
        ref,
        style: { touchAction: 'none' },
        onPointerDown: (event) => {
          // A real control on the card — let it work exactly as if this
          // card weren't draggable at all. No capture, no stopPropagation,
          // nothing: native focus/click/typing takes it from here.
          if (event.target.closest(INTERACTIVE_SELECTOR)) return
          if (typeof event.button === 'number' && event.button > 0) return
          if (drag.current) return

          // This card is taking the gesture — stop it before it reaches an
          // ancestor's own onPointerDown (an item card sits inside a
          // section card, and both are draggable). Happens synchronously
          // during pointerdown, independent of whether the move threshold
          // below ever fires — a plain click that never drags still
          // shouldn't also arm the parent.
          event.stopPropagation()

          const list = []
          for (let i = 0; i < length; i += 1) {
            const node = nodes.current.get(i)
            if (!node) return
            list.push(node)
          }
          // A single-element list still can't be REORDERED, but it can be
          // dragged out to delete — this is what makes a topic's last
          // remaining category draggable at all.
          if (list.length < 2 && !onDelete) return

          const handle = event.currentTarget
          const x0 = event.clientX
          const y0 = event.clientY
          let started = false

          const onMove = (e) => {
            if (!started) {
              if (Math.hypot(e.clientX - x0, e.clientY - y0) < ACTIVATE_PX) return
              started = true
              begin(index, list, x0, y0)
            }
            if (drag.current) {
              drag.current.pointerX = e.clientX
              drag.current.pointerY = e.clientY
            }
          }

          const detach = () => {
            handle.removeEventListener('pointermove', onMove)
            handle.removeEventListener('pointerup', onUp)
            handle.removeEventListener('pointercancel', onCancel)
          }
          function onUp() {
            detach()
            if (started) finish(true)
          }
          function onCancel() {
            detach()
            if (started) finish(false)
          }

          // Pointer capture routes every subsequent move/up back to this
          // element, so the drag survives the pointer leaving it — which it
          // immediately does, since the element slides away underneath.
          handle.setPointerCapture(event.pointerId)
          handle.addEventListener('pointermove', onMove)
          handle.addEventListener('pointerup', onUp)
          handle.addEventListener('pointercancel', onCancel)
        },
      }
    },
    [begin, disabled, finish, length, onDelete, register]
  )

  useEffect(() => () => {
    const d = drag.current
    if (!d) return
    drag.current = null
    cancelAnimationFrame(d.frame)
    window.removeEventListener('keydown', d.onKeyDown, true)
    document.body.style.userSelect = ''
    document.body.style.cursor = ''
    removeGhost(d)
    hideDeleteZone(d)
  }, [removeGhost, hideDeleteZone])

  return { dragProps, registerDeleteZone }
}
