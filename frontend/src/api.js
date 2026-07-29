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
export const publishSchedule = () => request('/schedule/publish', { method: 'POST' })

export const getAgentActions = () => request('/agent/actions')
export const proposeAgentChange = (staffMessage) =>
  request('/agent', { method: 'POST', body: JSON.stringify({ staff_message: staffMessage }) })
export const applyAgentProposal = (proposalId) =>
  request('/agent/apply', { method: 'POST', body: JSON.stringify({ proposal_id: proposalId }) })
