import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";

type Operation = "sync" | "export" | "playback";
type VideoStatus = {
  running: Operation | "queued" | null;
  error: string | null;
  playback_error: string | null;
  playback_ready: boolean;
  sync: { video_delay_seconds: number; matched_edges: number } | null;
  export: { telemetry_start_seconds: number; telemetry_end_seconds: number } | null;
};

async function videoRequest(url: string, operation?: Operation): Promise<VideoStatus> {
  const response = await fetch(`${url}/${operation ?? "status"}`, operation ? {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  } : { cache: "no-store" });
  if (!response.ok) {
    const message = await response.json().catch(() => null);
    throw new Error(typeof message?.detail === "string" ? message.detail : "Could not contact the video service.");
  }
  return response.json();
}

export function ReplayVideo({ clip, children, playbackSeconds, seekVersion, playing, onSyncedClip, onPlaybackTime,
  onVideoClockActive, onTogglePlayback, onDelete }: {
  clip: { name: string; url: string };
  children?: ReactNode;
  playbackSeconds: number;
  seekVersion: number;
  playing: boolean;
  onSyncedClip: (clip: { url: string; delay: number } | null) => void;
  onPlaybackTime: (seconds: number) => void;
  onVideoClockActive: (active: boolean) => void;
  onTogglePlayback?: () => void;
  onDelete?: () => void;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [duration, setDuration] = useState<number | null>(null);
  const [mediaError, setMediaError] = useState(false);
  const [status, setStatus] = useState<VideoStatus | null>(null);
  const [pending, setPending] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);
  const [statusAttempt, setStatusAttempt] = useState(0);
  const autoSyncStarted = useRef(false);
  const autoPlaybackStarted = useRef(false);
  const onPlaybackTimeRef = useRef(onPlaybackTime);
  const lastDelay = useRef<number | null>(null);
  const lastSource = useRef<string | null>(null);
  const lastSeekVersion = useRef<number | null>(null);
  useEffect(() => { onPlaybackTimeRef.current = onPlaybackTime; }, [onPlaybackTime]);
  const running = status?.running;
  const needsStatus = status === null || Boolean(running) || (!status?.playback_ready && !status?.error);
  const savedDelay = status?.sync?.video_delay_seconds ?? null;

  useEffect(() => {
    if (!status || status.sync || status.running || status.error || autoSyncStarted.current) return;
    autoSyncStarted.current = true;
    void start("sync");
  }, [status]);

  useEffect(() => {
    if (!status || status.playback_ready || status.running || (!status.sync && !status.error)
      || autoPlaybackStarted.current) return;
    autoPlaybackStarted.current = true;
    void start("playback");
  }, [status]);

  useEffect(() => {
    onSyncedClip(savedDelay === null ? null : { url: clip.url, delay: savedDelay });
  }, [clip.url, onSyncedClip, savedDelay]);

  useEffect(() => {
    let mounted = true;
    let timer: number | undefined;
    const check = async () => {
      try {
        const next = await videoRequest(clip.url);
        if (!mounted) return;
        setStatus(next);
        setRequestError(null);
        if (next.running || (!next.playback_ready && !next.error)) timer = window.setTimeout(check, 2000);
      } catch (error) {
        if (!mounted) return;
        setRequestError(String((error as Error).message));
        if (running) timer = window.setTimeout(check, 4000);
      }
    };
    if (needsStatus) void check();
    return () => { mounted = false; window.clearTimeout(timer); };
  }, [clip.url, running, needsStatus, statusAttempt]);

  const delay = status?.sync?.video_delay_seconds ?? 0;
  const videoTime = playbackSeconds + delay;
  const loading = duration === null || (status === null && requestError === null);
  const visible = !mediaError && !loading && videoTime >= 0 && videoTime < duration;
  const source = status?.playback_ready ? `${clip.url}/playback` : clip.url;
  useEffect(() => { setMediaError(false); }, [source]);
  useLayoutEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    if (!visible) {
      video.pause();
      onVideoClockActive(false);
      return;
    }
    const delayChanged = lastDelay.current !== null && lastDelay.current !== delay;
    const sourceChanged = lastSource.current !== source;
    const seekChanged = lastSeekVersion.current !== seekVersion;
    lastDelay.current = delay;
    lastSource.current = source;
    lastSeekVersion.current = seekVersion;
    if (delayChanged || sourceChanged || seekChanged || (!playing && Math.abs(video.currentTime - videoTime) > 0.025)) {
      video.currentTime = videoTime;
    }
    if (playing && video.paused) void video.play().catch(() => onVideoClockActive(false));
    if (!playing && !video.paused) video.pause();
    if (!playing) onVideoClockActive(false);
  }, [delay, onVideoClockActive, playing, seekVersion, source, videoTime, visible]);

  useEffect(() => {
    const video = videoRef.current as (HTMLVideoElement & {
      requestVideoFrameCallback?: (callback: (now: number, metadata: { mediaTime: number }) => void) => number;
      cancelVideoFrameCallback?: (handle: number) => void;
    }) | null;
    if (!video || !visible || !playing) return;
    let active = true;
    let callbackId = 0;
    let animationFrame = 0;
    let lastReport = -Infinity;
    onVideoClockActive(true);
    const frame = (now: number, metadata: { mediaTime: number }) => {
      if (!active) return;
      if (now - lastReport >= 33) {
        lastReport = now;
        onPlaybackTimeRef.current(metadata.mediaTime - delay);
      }
      callbackId = video.requestVideoFrameCallback!(frame);
    };
    if (video.requestVideoFrameCallback) {
      callbackId = video.requestVideoFrameCallback(frame);
      return () => {
        active = false;
        video.cancelVideoFrameCallback?.(callbackId);
      };
    }
    const update = (now: number) => {
      if (!active) return;
      if (now - lastReport >= 33) {
        lastReport = now;
        onPlaybackTimeRef.current(video.currentTime - delay);
      }
      animationFrame = window.requestAnimationFrame(update);
    };
    animationFrame = window.requestAnimationFrame(update);
    return () => {
      active = false;
      window.cancelAnimationFrame(animationFrame);
    };
  }, [delay, onVideoClockActive, playing, source, visible]);

  async function start(operation: Operation) {
    setPending(true);
    setRequestError(null);
    try {
      setStatus(await videoRequest(clip.url, operation));
    } catch (error) {
      setRequestError((error as Error).message);
    } finally {
      setPending(false);
    }
  }
  const busy = pending || Boolean(running);
  const removeClip = async () => {
    if (!window.confirm(`Delete ${clip.name}?`)) return;
    setPending(true);
    try {
      const response = await fetch(clip.url, { method: "DELETE" });
      if (!response.ok) {
        const message = await response.json().catch(() => null);
        setRequestError(typeof message?.detail === "string" ? message.detail : "Could not delete this clip.");
      } else window.location.reload();
    } catch {
      setRequestError("Could not contact the replay service.");
    } finally {
      setPending(false);
    }
  };

  return <section className="replay-video panel">
    <div className="replay-video-header">
      <div className="video-heading">
        <div><p className="eyebrow">Synchronized camera</p><strong>{clip.name}</strong></div>
        {children}
        {onDelete ? <button type="button" onClick={onDelete}>Delete clip</button> : <button type="button" onClick={() => void removeClip()}>Delete clip</button>}
      </div>
      <div className="video-actions">
        <button type="button" onClick={() => status ? void start("sync") : setStatusAttempt(value => value + 1)}
          disabled={busy || (!status && !requestError)}>{running === "queued" ? "Alignment queued…" : running === "sync" ? "Syncing…" : status ? "Sync video" : "Retry loading sync"}</button>
        <button type="button" onClick={() => void start("export")} disabled={busy || !status?.sync}>
          {running === "queued" ? "Alignment queued…" : running === "export" ? "Exporting…" : "Export trimmed MP4"}
        </button>
        {!status?.playback_ready && <button type="button" onClick={() => void start("playback")} disabled={busy || (!status && !requestError)}>
          {running === "playback" ? "Preparing smooth playback…" : status?.playback_error ? "Retry playback optimization" : "Optimize playback"}
        </button>}
        {status?.export && <a href={`${clip.url}/download`}>Download trimmed MP4</a>}
      </div>
      <div className="video-sync-status" aria-live="polite">
        {status?.sync && <small>
          {delay === 0 ? "No video delay" : `Video ${Math.abs(delay).toFixed(3)} s ${delay > 0 ? "behind" : "ahead"}`}
          {" · "}{status.sync.matched_edges} LED matches
        </small>}
        {running === "queued" && <small>LED alignment queued…</small>}
        {running === "sync" && <small>Aligning LED flashes…</small>}
        {running === "export" && <small>Exporting synchronized clip…</small>}
        {running === "playback" && <small>Preparing a smaller 720p playback copy. The uploaded original stays intact.</small>}
        {status?.playback_ready && <small>Optimized 720p playback ready</small>}
        {(requestError || status?.error) && <small className="video-sync-error">{requestError || status?.error}</small>}
      </div>
    </div>
    <div className="video-stage" onClick={onTogglePlayback}>
      <video key={source} ref={videoRef} src={source} muted playsInline preload={status?.playback_ready ? "auto" : "metadata"} hidden={!visible}
        onPause={() => onVideoClockActive(false)}
        onLoadedMetadata={event => {
          const length = event.currentTarget.duration;
          setDuration(Number.isFinite(length) ? length : null);
        }}
        onError={() => setMediaError(true)} />
      {!visible && <div className="black-frame">
        {mediaError ? "Video could not be loaded" : loading ? "Loading video…" : videoTime < 0 ? "Video has not started" : "Video ended"}
      </div>}
    </div>
  </section>;
}
