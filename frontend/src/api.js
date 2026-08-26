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

export const getComplaintMonths = () => request('/complaints/months')

// scope='month' (default) + no month = today's tab, byte-identical to the
// original no-arg getComplaints(). scope='all' reads every month in one
// request — what search needs, since it always spans every month.
export const getComplaints = (scope = 'month', month) => {
  const params = new URLSearchParams()
  if (scope) params.set('scope', scope)
  if (month) params.set('month', month)
  return request(`/complaints?${params.toString()}`)
}

export const updateComplaint = (row, patch, month) =>
  request(`/complaints/${row}${month ? `?month=${encodeURIComponent(month)}` : ''}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  })
export const editComplaintDetails = (row, details, month) => updateComplaint(row, { action: 'edit', details }, month)
export const updateComplaintFields = (row, fields, month) => updateComplaint(row, { action: 'update', fields }, month)

export const createComplaint = (body) => request('/complaints', { method: 'POST', body: JSON.stringify(body) })

export const getComplaintColors = () => request('/complaints/colors')
export const setComplaintColor = (monthTab, row, color) =>
  request('/complaints/colors/manual', { method: 'PUT', body: JSON.stringify({ month_tab: monthTab, row, color: color || null }) })
export const createComplaintColorRule = (rule) =>
  request('/complaints/colors/rules', { method: 'POST', body: JSON.stringify(rule) })
export const updateComplaintColorRule = (ruleId, patch) =>
  request(`/complaints/colors/rules/${ruleId}`, { method: 'PATCH', body: JSON.stringify(patch) })
export const deleteComplaintColorRule = (ruleId) => request(`/complaints/colors/rules/${ruleId}`, { method: 'DELETE' })

export const deleteComplaint = (row, month, expect) => {
  const params = new URLSearchParams()
  if (month) params.set('month', month)
  if (expect) params.set('expect', expect)
  const qs = params.toString()
  return request(`/complaints/${row}${qs ? `?${qs}` : ''}`, { method: 'DELETE' })
}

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
