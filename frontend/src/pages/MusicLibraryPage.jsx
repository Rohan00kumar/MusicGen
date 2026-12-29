import React, { useState } from 'react'
import { ExternalLink, ShieldAlert, ShieldCheck, Upload } from 'lucide-react'
import { StatusBadge } from '../components/StatusBadge'
import { api } from '../services/api'

export function MusicLibraryPage({ tracks, onRefresh }) {
  const [title, setTitle] = useState('')
  const [genre, setGenre] = useState('Epic Cinematic')
  const [shareUrl, setShareUrl] = useState('')
  const [licenseRef, setLicenseRef] = useState('')
  const [commercial, setCommercial] = useState(false)
  const [file, setFile] = useState(null)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  async function handleImport(e) {
    e.preventDefault()
    if (!file || !title) {
      setMsg('Please provide both a song title and an authorized MP3/WAV file.')
      return
    }
    setBusy(true)
    setMsg('')
    try {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('title', title)
      fd.append('genre', genre)
      fd.append('provider', shareUrl.toLowerCase().includes('suno') ? 'suno' : 'user_import')
      fd.append('share_url', shareUrl)
      fd.append('license_reference', licenseRef || 'user-supplied-authorized')
      fd.append('export_authorized', 'true')
      fd.append('commercial_use_allowed', String(commercial))
      await api.importAudioFile(fd)
      setTitle('')
      setShareUrl('')
      setLicenseRef('')
      setFile(null)
      setMsg('Authorized audio imported and analyzed successfully.')
      onRefresh()
    } catch (err) {
      setMsg(`Import error: ${err.message}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-white">Music Library</h2>
        <p className="text-sm text-slate-400">Generated tracks, authorized audio imports, licensing status, and audio analysis metrics.</p>
      </div>

      <form onSubmit={handleImport} className="studio-card space-y-4">
        <div className="flex items-center gap-2 text-sm font-semibold text-white">
          <Upload className="h-4 w-4 text-gold" />
          Import Authorized Audio (MP3 / WAV / FLAC / OGG)
        </div>
        <div className="grid gap-3 md:grid-cols-4">
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Song title" className="rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white" />
          <input value={genre} onChange={(e) => setGenre(e.target.value)} placeholder="Genre" className="rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white" />
          <input value={shareUrl} onChange={(e) => setShareUrl(e.target.value)} placeholder="Optional Suno share URL" className="rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white" />
          <input value={licenseRef} onChange={(e) => setLicenseRef(e.target.value)} placeholder="License reference" className="rounded-xl border border-borderdim bg-panel px-3 py-2 text-sm text-white" />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-4">
            <input type="file" accept=".wav,.mp3,.flac,.ogg,.m4a" onChange={(e) => setFile(e.target.files?.[0] || null)} className="text-xs text-slate-300" />
            <label className="flex items-center gap-2 text-xs text-slate-300">
              <input type="checkbox" checked={commercial} onChange={(e) => setCommercial(e.target.checked)} className="accent-gold" />
              Commercial use permitted by license
            </label>
          </div>
          <button type="submit" className="btn-primary" disabled={busy}>Import Audio</button>
        </div>
        {msg && <p className="text-xs text-gold">{msg}</p>}
      </form>

      <div className="grid gap-4 lg:grid-cols-2">
        {(tracks || []).map((track) => (
          <div key={track.id} className="studio-card space-y-3">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-base font-semibold text-white">{track.title}</h3>
                <p className="text-xs text-slate-400">
                  {track.genre} · Provider: <span className="text-cyanaccent">{track.provider}</span> · {track.duration_seconds?.toFixed(1)}s
                </p>
              </div>
              <div className="flex flex-col items-end gap-1">
                <StatusBadge status={track.generation_status} />
                {track.is_dry_run_fixture && <StatusBadge status="DRY_RUN" />}
              </div>
            </div>

            {track.audio_url && (
              <audio controls className="w-full" src={track.normalized_audio_url || track.audio_url} />
            )}

            <div className="flex flex-wrap items-center gap-3 text-xs">
              {track.commercial_use_allowed ? (
                <span className="inline-flex items-center gap-1 text-emerald-300"><ShieldCheck className="h-3.5 w-3.5" /> Commercial Cleared</span>
              ) : (
                <span className="inline-flex items-center gap-1 text-amber-300"><ShieldAlert className="h-3.5 w-3.5" /> Non-Commercial / Restricted</span>
              )}
              {track.share_url && (
                <a href={track.share_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-cyanaccent hover:underline">
                  Share URL <ExternalLink className="h-3 w-3" />
                </a>
              )}
              {track.analysis && (
                <span className="text-slate-400">
                  {track.analysis.bpm} BPM · {track.analysis.loudness_lufs} LUFS · {track.analysis.silence_percentage}% silence
                </span>
              )}
            </div>
            <p className="line-clamp-2 text-[11px] text-slate-500">{track.generation_prompt}</p>
          </div>
        ))}
        {(!tracks || tracks.length === 0) && (
          <div className="studio-card text-sm text-slate-400">No tracks yet. Run a dry-run test or import an authorized audio file above.</div>
        )}
      </div>
    </div>
  )
}
