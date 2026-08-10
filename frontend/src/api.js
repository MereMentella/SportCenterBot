const BASE = '/api'

async function request(path, options) {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}))
    throw new Error(detail.detail || `${res.status} ${res.statusText}`)
  }
  return res.status === 204 ? null : res.json()
}

export const getKb = () => request('/kb')
export const saveKb = (kb) => request('/kb', { method: 'PUT', body: JSON.stringify(kb) })

export const getNotices = () => request('/notices')
export const createNotice = (notice) => request('/notices', { method: 'POST', body: JSON.stringify(notice) })
export const updateNotice = (id, patch) => request(`/notices/${id}`, { method: 'PATCH', body: JSON.stringify(patch) })
export const deleteNotice = (id) => request(`/notices/${id}`, { method: 'DELETE' })

export const getComplaints = () => request('/complaints')
export const updateComplaint = (row, patch) => request(`/complaints/${row}`, { method: 'PATCH', body: JSON.stringify(patch) })
export const editComplaintDetails = (row, details) => updateComplaint(row, { action: 'edit', details })

export const getSchedule = () => request('/schedule')
export const saveSchedule = (schedule) => request('/schedule', { method: 'PUT', body: JSON.stringify(schedule) })
export const getScheduleMonths = () => request('/schedule/months')
export const getScheduleMonth = (monthKey) => request(`/schedule/${monthKey}`)
export const saveScheduleMonth = (monthKey, schedule) =>
  request(`/schedule/${monthKey}`, { method: 'PUT', body: JSON.stringify(schedule) })
export const publishSchedule = (monthKey) =>
  request('/schedule/publish', { method: 'POST', body: JSON.stringify({ month_key: monthKey }) })

export const getRoster = () => request('/roster')
export const saveRoster = (roster) => request('/roster', { method: 'PUT', body: JSON.stringify(roster) })
export const getRosterWeek = (sunday) => request(`/roster/week/${sunday}`)
export const saveRosterWeek = (sunday, week) => request(`/roster/week/${sunday}`, { method: 'PUT', body: JSON.stringify(week) })
export const generateRosterWeek = (sunday, answers) =>
  request(`/roster/week/${sunday}/generate`, { method: 'POST', body: JSON.stringify({ answers: answers || null }) })

export const getAgentActions = () => request('/agent/actions')
export const proposeAgentChange = (staffMessage, sessionId) =>
  request('/agent', { method: 'POST', body: JSON.stringify({ staff_message: staffMessage, session_id: sessionId ?? null }) })
export const applyAgentProposal = (proposalId, sessionId) =>
  request('/agent/apply', { method: 'POST', body: JSON.stringify({ proposal_id: proposalId, session_id: sessionId ?? null }) })
export const rejectAgentProposal = (sessionId) =>
  request('/agent/reject', { method: 'POST', body: JSON.stringify({ session_id: sessionId }) })
export const resetAgentSession = (sessionId) =>
  request('/agent/reset', { method: 'POST', body: JSON.stringify({ session_id: sessionId }) })
