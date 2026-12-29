import React, { useState } from 'react'
import { Download, Film } from 'lucide-react'
import { StatusBadge } from '../components/StatusBadge'
import { api } from '../services/api'

export function VideoStudioPage({ videos, tracks, posters, onRefresh }) {
  const [trackId, setTrackId] = useState('')
  const [posterId, setPosterId] = useState('')
  const [template, setTemplate] = useState('cinematic')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  async function handleRender(e) {
    e.preventDefault()
    const tid = Number(trackId || tracks?.[0]?.id)
    const pid = Number(posterId || posters?.[0]?.id)
    if (!tid || !pid) {
      setMsg('Select both a music track and a poster image.')
      return
    }
    setBusy(true)
    setMsg('')
    try {
      await api.renderVideo({ track_id: tid, poster_id: pid, template, width: 1920, height: 1080, fps: 30, include_watermark: true, dry_run: true })
      setMsg('Video rendered successfully via FFmpeg.')
      onRefresh()
    } catch (err) {
      setMsg(`Render error: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-white">Video Studio</h2>
        <p className="text-sm text-slate-400">FFmpeg 1080p MP4 rendering across 5 templates: Cinematic, Audio Visualizer, Lo-fi, Dark Fantasy, and Lyrics.</p>
      </div>

      <form onSubmit={handleRender} className="studio-card space-y-3">
        <div className="grid gap-3 md:grid-cols-4">
          <select value={trackId} onChange={(e) => setTrackId(e.target.value)} className="rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white">
            <option value="">Select track...</option>
            {(tracks || []).filter((t) => t.audio_url).map((t) => (
              <option key={t.id} value={t.id}>{t.title}</option>
            ))}
          </select>
          <select value={posterId} onChange={(e) => setPosterId(e.target.value)} className="rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white">
            <option value="">Select poster...</option>
            {(posters || []).map((p) => (
              <option key={p.id} value={p.id}>#{p.id} {p.visual_style}</option>
            ))}
          </select>
          <select value={template} onChange={(e) => setTemplate(e.target.value)} className="rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white">
            <option value="cinematic">Template A: Cinematic</option>
            <option value="visualizer">Template B: Audio Visualizer</option>
            <option value="lofi">Template C: Lo-fi</option>
            <option value="dark_fantasy">Template D: Dark Fantasy</option>
            <option value="lyrics">Template E: Lyrics Video</option>
          </select>
          <button type="submit" className="btn-primary" disabled={busy}>
            <Film className="h-4 w-4" /> Render Video
          </button>
        </div>
        {msg && <p className="text-xs text-gold">{msg}</p>}
      </form>

      <div className="grid gap-4 lg:grid-cols-2">
        {(videos || []).map((v) => (
          <div key={v.id} className="studio-card space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="text-base font-semibold text-white">{v.title}</h3>
                <p className="text-xs text-slate-400">
                  {v.width}×{v.height}@{v.fps}fps · {v.template} · {v.duration_seconds?.toFixed(1)}s · {(v.file_size_bytes / 1024 / 1024).toFixed(2)} MB
                </p>
              </div>
              <div className="flex items-center gap-1.5">
                <StatusBadge status={v.render_status} />
                {v.is_dry_run_fixture && <StatusBadge status="DRY_RUN" />}
              </div>
            </div>
            {v.video_url && v.render_status === 'COMPLETED' && (
              <video controls poster={v.thumbnail_url || undefined} className="aspect-video w-full rounded-xl bg-black" src={v.video_url} />
            )}
            {v.render_error && <p className="text-xs text-rose-300">{v.render_error}</p>}
            {v.video_url && v.render_status === 'COMPLETED' && (
              <a href={v.video_url} download className="btn-secondary w-fit text-xs">
                <Download className="h-3.5 w-3.5" /> Download MP4
              </a>
            )}
          </div>
        ))}
        {(!videos || videos.length === 0) && (
          <div className="studio-card text-sm text-slate-400">No rendered videos yet. Ensure FFmpeg is installed and run a render above.</div>
        )}
      </div>
    </div>
  )
}
