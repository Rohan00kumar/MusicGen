import React, { useState } from 'react'
import { CheckCircle2, ExternalLink, Link2, ShieldCheck, XCircle } from 'lucide-react'
import { StatusBadge } from '../components/StatusBadge'
import { api } from '../services/api'

export function PublishingStudioPage({ uploads, youtubeStatus, onRefresh }) {
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  async function handleConnect() {
    setBusy(true)
    setMsg('')
    try {
      const { authorization_url } = await api.startYouTubeOAuth()
      window.open(authorization_url, '_blank', 'noopener,noreferrer')
      setMsg('Opened Google OAuth 2.0 consent screen in a new tab.')
    } catch (err) {
      setMsg(`OAuth error: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function handleDisconnect() {
    await api.disconnectYouTube()
    onRefresh()
  }

  async function handleApprove(id, approved) {
    setBusy(true)
    setMsg('')
    try {
      await api.approveUpload(id, { approved, publish_now: false })
      setMsg(approved ? 'Upload approved for publishing.' : 'Upload rejected.')
      onRefresh()
    } catch (err) {
      setMsg(`Approval error: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-white">Publishing Studio</h2>
        <p className="text-sm text-slate-400">YouTube OAuth 2.0 authorization, rights verification, synthetic content disclosure, and private upload approval queue.</p>
      </div>

      <div className="studio-card flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Link2 className="h-4 w-4 text-gold" />
            YouTube Channel Connection
          </div>
          {youtubeStatus?.connected ? (
            <p className="mt-1 text-xs text-emerald-300">
              Connected: <strong>{youtubeStatus.channel?.title || 'Authorized Channel'}</strong> ({youtubeStatus.channel?.subscribers ?? 0} subscribers)
            </p>
          ) : (
            <p className="mt-1 text-xs text-slate-400">
              {youtubeStatus?.oauth_configured
                ? 'OAuth credentials configured. Click Connect to authorize your channel.'
                : 'Add YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in Settings to connect your channel.'}
            </p>
          )}
        </div>
        {youtubeStatus?.connected ? (
          <button className="btn-danger" onClick={handleDisconnect}>Disconnect</button>
        ) : (
          <button className="btn-primary" onClick={handleConnect} disabled={busy || !youtubeStatus?.oauth_configured}>
            Connect YouTube OAuth
          </button>
        )}
      </div>

      {msg && <div className="rounded-xl border border-gold/40 bg-gold/10 px-4 py-2 text-xs text-gold">{msg}</div>}

      <div className="space-y-4">
        {(uploads || []).map((u) => (
          <div key={u.id} className="studio-card grid gap-4 md:grid-cols-4">
            <div>
              {u.thumbnail_url ? (
                <img src={u.thumbnail_url} alt={u.title} className="aspect-video w-full rounded-xl object-cover" />
              ) : (
                <div className="flex aspect-video w-full items-center justify-center rounded-xl bg-panel text-xs text-slate-500">No thumbnail</div>
              )}
            </div>
            <div className="space-y-2 md:col-span-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-base font-semibold text-white">{u.title}</h3>
                <div className="flex flex-wrap gap-1.5">
                  <StatusBadge status={u.upload_status} />
                  <StatusBadge status={u.approval_status} />
                </div>
              </div>
              <p className="line-clamp-3 whitespace-pre-line text-xs text-slate-400">{u.description}</p>
              <div className="flex flex-wrap items-center gap-3 text-xs">
                <span className={u.rights_verified ? 'text-emerald-300' : 'text-rose-300'}>
                  <ShieldCheck className="mr-1 inline h-3.5 w-3.5" />
                  Rights: {u.rights_verified ? 'Verified' : 'Blocked'}
                </span>
                <span className={u.quality_verified ? 'text-emerald-300' : 'text-amber-300'}>
                  Quality: {u.quality_verified ? 'Passed' : 'Pending'}
                </span>
                <span className="text-cyanaccent">Synthetic Media Disclosed: {u.contains_synthetic_media ? 'Yes' : 'No'}</span>
                <span className="text-slate-400">Visibility: {u.privacy_status}</span>
                {u.youtube_url && (
                  <a href={u.youtube_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-gold hover:underline">
                    Open on YouTube <ExternalLink className="h-3 w-3" />
                  </a>
                )}
              </div>
              {u.error_message && <p className="text-xs text-amber-300">{u.error_message}</p>}
              {u.approval_status === 'PENDING' && (
                <div className="flex gap-2 pt-1">
                  <button className="btn-primary py-1.5 text-xs" onClick={() => handleApprove(u.id, true)} disabled={busy}>
                    <CheckCircle2 className="h-3.5 w-3.5" /> Approve Upload
                  </button>
                  <button className="btn-danger py-1.5 text-xs" onClick={() => handleApprove(u.id, false)} disabled={busy}>
                    <XCircle className="h-3.5 w-3.5" /> Reject
                  </button>
                </div>
              )}
            </div>
          </div>
        ))}
        {(!uploads || uploads.length === 0) && (
          <div className="studio-card text-sm text-slate-400">No uploads queued yet.</div>
        )}
      </div>
    </div>
  )
}
