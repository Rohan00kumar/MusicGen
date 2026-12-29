const API_BASE = import.meta.env.VITE_API_BASE || '/api'

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: options.body instanceof FormData ? undefined : { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      const data = await res.json()
      msg = data.detail || data.message || msg
    } catch {
      // ignore non-json error
    }
    throw new Error(msg)
  }
  return res.json()
}

export const api = {
  getOverview: () => request('/overview'),
  getHealth: () => request('/health'),
  getWorkflows: () => request('/workflows'),
  runWorkflow: (payload, runAsync = true) =>
    request(`/workflows/run?run_async=${runAsync}`, { method: 'POST', body: JSON.stringify(payload) }),
  pauseWorkflow: (id) => request(`/workflows/${id}/pause`, { method: 'POST' }),
  resumeWorkflow: (id) => request(`/workflows/${id}/resume`, { method: 'POST' }),
  stopWorkflow: (id) => request(`/workflows/${id}/stop`, { method: 'POST' }),
  retryStage: (id, stage_name) =>
    request(`/workflows/${id}/retry`, { method: 'POST', body: JSON.stringify({ stage_name }) }),
  skipStage: (id, stage_name, reason = 'Manual skip') =>
    request(`/workflows/${id}/skip`, { method: 'POST', body: JSON.stringify({ stage_name, reason }) }),
  updateSchedule: (payload) => request('/scheduler', { method: 'POST', body: JSON.stringify(payload) }),

  getMusic: () => request('/music'),
  importAudioFile: (formData) => request('/music/import-file', { method: 'POST', body: formData }),
  importAudioUrl: (payload) => request('/music/import-url', { method: 'POST', body: JSON.stringify(payload) }),
  regenerateMusic: (id, payload) =>
    request(`/music/${id}/regenerate`, { method: 'POST', body: JSON.stringify(payload) }),

  getPosters: () => request('/posters'),
  generatePoster: (payload, dryRun = false) =>
    request(`/posters/generate?dry_run=${dryRun}`, { method: 'POST', body: JSON.stringify(payload) }),

  getVideos: () => request('/videos'),
  renderVideo: (payload) => request('/videos/render', { method: 'POST', body: JSON.stringify(payload) }),

  getYouTubeStatus: () => request('/youtube/status'),
  startYouTubeOAuth: () => request('/youtube/oauth/start'),
  disconnectYouTube: () => request('/youtube/disconnect', { method: 'POST' }),
  getUploads: () => request('/uploads'),
  approveUpload: (id, payload) =>
    request(`/uploads/${id}/approve`, { method: 'POST', body: JSON.stringify(payload) }),

  getAnalytics: (insights = false) => request(`/analytics?insights=${insights}`),
  collectAnalytics: () => request('/analytics/collect', { method: 'POST' }),

  getLicenses: () => request('/licenses'),
  getLogs: (runId) => request(runId ? `/logs?run_id=${runId}` : '/logs'),
  getNotifications: () => request('/notifications'),
  markNotificationsRead: () => request('/notifications/read-all', { method: 'POST' }),

  getSettings: () => request('/settings'),
  updateSettings: (values) => request('/settings', { method: 'PUT', body: JSON.stringify({ values }) }),
}
