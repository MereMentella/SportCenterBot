import { getComplaintMonths, getComplaints, getComplaintColors } from './api'

// Kicked off once at app boot (see Dashboard.jsx) so the current month's
// פניות ציבור is already in flight — often already resolved — by the time
// staff actually click into that tab, instead of only starting the fetch
// once Complaints.jsx mounts. Consumed exactly once: after Complaints.jsx
// reads it, a later remount (revisiting the tab) fetches fresh as normal,
// since a remount exists precisely to show current data, not app-boot-stale
// data from whenever the app happened to open.
let pending = null

export function prefetchCurrentMonthComplaints() {
  if (!pending) {
    pending = Promise.all([getComplaintMonths(), getComplaints('month'), getComplaintColors()])
  }
  return pending
}

export function consumeComplaintsPrefetch() {
  const result = pending
  pending = null
  return result
}
