import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";

type Operation = "sync" | "export" | "playback" | "hls";
type VideoStatus = {
  running: Operation | "queued" | null;
  error: string | null;
  playback_error: string | null;
  playback_ready: boolean;
  hls_error: string | null;
  hls_ready: boolean;
  sync: { video_delay_seconds: number; matched_edges: number } | null;
  export: { telemetry_start_seconds: number; telemetry_end_seconds: number } | null;
};

export type VideoQualityLevel = { index: number; label: string; height: number; bitrate: number };
export const ORIGINAL_QUALITY = -2;
export type VideoQualityState = {
  levels: VideoQualityLevel[];
  selected: number;
  active: number;
  hlsReady: boolean;
  setSelected: (level: number) => void;
};

const QUALITY_KEY = "ftc.replay.video.quality";

function readSavedQuality(): string {
  try { return localStorage.getItem(QUALITY_KEY) ?? "auto"; } catch { return "auto"; }
}

function saveQuality(value: string): void {
  try { localStorage.setItem(QUALITY_KEY, value); } catch { /* Optional preference. */ }
}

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
  onVideoClockActive, onTogglePlayback, onDelete, onQualityChange, muted = true }: {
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
  onQualityChange?: (quality: VideoQualityState | null) => void;
  muted?: boolean;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    if (videoRef.current) videoRef.current.muted = muted;
  }, [muted]);
  const hlsRef = useRef<import("hls.js").default | null>(null);
  const [duration, setDuration] = useState<number | null>(null);
  const [mediaError, setMediaError] = useState(false);
  const [buffering, setBuffering] = useState(false);
  const [hlsFallback, setHlsFallback] = useState(false);
  const [status, setStatus] = useState<VideoStatus | null>(null);
  const [pending, setPending] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);
  const [statusAttempt, setStatusAttempt] = useState(0);
  const [levels, setLevels] = useState<VideoQualityLevel[]>([]);
  const [selectedLevel, setSelectedLevel] = useState(-1);
  const [activeLevel, setActiveLevel] = useState(-1);
  const [useOriginal, setUseOriginal] = useState(false);
  const autoSyncStarted = useRef(false);
  const autoHlsStarted = useRef(false);
  const onPlaybackTimeRef = useRef(onPlaybackTime);
  const onQualityChangeRef = useRef(onQualityChange);
  const lastDelay = useRef<number | null>(null);
  const lastSource = useRef<string | null>(null);
  const lastSeekVersion = useRef<number | null>(null);
  useEffect(() => { onPlaybackTimeRef.current = onPlaybackTime; }, [onPlaybackTime]);
  useEffect(() => { onQualityChangeRef.current = onQualityChange; }, [onQualityChange]);
  const running = status?.running;
  const needsStatus = status === null || Boolean(running) || (!status?.hls_ready && !status?.hls_error);
  const savedDelay = status?.sync?.video_delay_seconds ?? null;

  useEffect(() => {
    if (!status || status.sync || status.running || status.error || autoSyncStarted.current) return;
    autoSyncStarted.current = true;
    void start("sync");
  }, [status]);

  useEffect(() => {
    if (!status || status.hls_ready || status.hls_error || status.running
      || (!status.sync && !status.error && !status.playback_ready) || autoHlsStarted.current) return;
    autoHlsStarted.current = true;
    void start("hls");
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
        if (next.running || (!next.hls_ready && !next.hls_error)) timer = window.setTimeout(check, 2500);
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
  const hlsAvailable = Boolean(status?.hls_ready && !hlsFallback && !useOriginal);
  const mp4Fallback = !useOriginal && status?.playback_ready ? `${clip.url}/playback` : clip.url;
  // Wait for status before choosing a source so the browser does not probe the huge original MP4 first.
  const source = status === null && requestError === null
    ? null
    : hlsAvailable ? `${clip.url}/hls/master.m3u8` : mp4Fallback;
  const usingHls = Boolean(hlsAvailable && source?.endsWith("/hls/master.m3u8"));
  const loading = duration === null || source === null;
  const visible = !mediaError && !loading && videoTime >= 0 && videoTime < duration;

  useEffect(() => {
    setMediaError(false);
    setBuffering(false);
    setDuration(null);
  }, [source]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !source) return;
    if (!usingHls) {
      if (!useOriginal) {
        setLevels([]);
        setSelectedLevel(-1);
        setActiveLevel(-1);
      }
      video.src = source;
      return;
    }
    let cancelled = false;
    let localHls: import("hls.js").default | null = null;
    void import("hls.js").then(({ default: Hls }) => {
      if (cancelled) return;
      if (Hls.isSupported()) {
        const hls = new Hls({
          enableWorker: true,
          autoStartLoad: true,
          startLevel: -1,
          capLevelToPlayerSize: true,
          // Start conservatively and drop quality quickly when buffering on high-bitrate clips.
          abrEwmaDefaultEstimate: 500_000,
          abrEwmaFastVoD: 1.5,
          abrEwmaSlowVoD: 3.0,
          abrBandWidthFactor: 0.7,
          abrBandWidthUpFactor: 0.5,
          maxStarvationDelay: 2,
          maxLoadingDelay: 2,
          maxBufferLength: 30,
          maxMaxBufferLength: 60,
          backBufferLength: 15,
          fragLoadingMaxRetry: 4,
          manifestLoadingMaxRetry: 3,
        });
        localHls = hls;
        hlsRef.current = hls;
        hls.on(Hls.Events.MEDIA_ATTACHED, () => {
          if (!cancelled) hls.loadSource(source);
        });
        hls.on(Hls.Events.MANIFEST_PARSED, (_event, data) => {
          if (cancelled) return;
          const nextLevels = data.levels.map((level, index) => ({
            index,
            height: level.height || 0,
            bitrate: level.bitrate || 0,
            label: level.height ? `${level.height}p` : `${Math.round((level.bitrate || 0) / 1000)}k`,
          }));
          setLevels(nextLevels);
          const saved = readSavedQuality();
          const match = saved === "auto" ? -1 : nextLevels.findIndex(item => String(item.height) === saved);
          setSelectedLevel(match);
          if (match >= 0) hls.currentLevel = match;
        });
        hls.on(Hls.Events.LEVEL_SWITCHED, (_event, data) => {
          if (!cancelled) setActiveLevel(data.level);
        });
        hls.on(Hls.Events.ERROR, (_event, data) => {
          if (cancelled || !data.fatal) return;
          if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
            hls.startLoad();
          } else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
            hls.recoverMediaError();
          } else {
            hls.destroy();
            hlsRef.current = null;
            setHlsFallback(true);
          }
        });
        hls.attachMedia(video);
        return;
      }
      if (video.canPlayType("application/vnd.apple.mpegurl")) {
        setLevels([]);
        video.src = source;
        return;
      }
      setHlsFallback(true);
    }).catch(() => {
      if (!cancelled) setHlsFallback(true);
    });
    return () => {
      cancelled = true;
      setActiveLevel(-1);
      if (localHls) {
        localHls.destroy();
        if (hlsRef.current === localHls) hlsRef.current = null;
      }
    };
  }, [source, usingHls]);

  const selectQuality = (level: number) => {
    if (level === ORIGINAL_QUALITY) {
      setUseOriginal(true);
      setSelectedLevel(ORIGINAL_QUALITY);
      return;
    }
    const wasOriginal = useOriginal;
    setUseOriginal(false);
    setSelectedLevel(level);
    const chosen = level < 0 ? "auto" : String(levels.find(item => item.index === level)?.height ?? "auto");
    saveQuality(chosen);
    if (!wasOriginal && hlsRef.current) hlsRef.current.currentLevel = level;
  };

  useEffect(() => {
    const callback = onQualityChangeRef.current;
    if (!callback) return;
    if (levels.length > 0 || status?.hls_ready) {
      callback({ levels, selected: selectedLevel, active: activeLevel, hlsReady: Boolean(status?.hls_ready), setSelected: selectQuality });
    } else callback(null);
  }, [activeLevel, levels, selectedLevel, status?.hls_ready, useOriginal]);

  useEffect(() => () => { onQualityChangeRef.current?.(null); }, []);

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
  const activeLevelLabel = levels.find(item => item.index === activeLevel)?.label;

  return <section className="replay-video panel">
    <div className="replay-video-header">
      <div className="video-heading">
        <div><p className="eyebrow">Synchronized camera</p><strong>{clip.name}</strong></div>
        {children}
        {(levels.length > 0 || status?.hls_ready) && <label>Quality
          <select value={selectedLevel} onChange={event => selectQuality(Number(event.target.value))}>
            <option value={-1}>{!useOriginal && activeLevelLabel ? `Auto (${activeLevelLabel})` : "Auto"}</option>
            {levels.map(level => <option key={level.index} value={level.index}>{level.label}</option>)}
            <option value={ORIGINAL_QUALITY}>Original</option>
          </select>
        </label>}
        {onDelete ? <button type="button" onClick={onDelete}>Delete clip</button> : <button type="button" onClick={() => void removeClip()}>Delete clip</button>}
      </div>
      <div className="video-actions">
        <button type="button" onClick={() => status ? void start("sync") : setStatusAttempt(value => value + 1)}
          disabled={busy || (!status && !requestError)}>{running === "queued" ? "Alignment queued…" : running === "sync" ? "Syncing…" : status ? "Sync video" : "Retry loading sync"}</button>
        <button type="button" onClick={() => void start("export")} disabled={busy || !status?.sync}>
          {running === "queued" ? "Alignment queued…" : running === "export" ? "Exporting…" : "Export trimmed MP4"}
        </button>
        {!status?.hls_ready && <button type="button" onClick={() => void start("hls")} disabled={busy || (!status && !requestError)}>
          {running === "hls" ? "Preparing adaptive stream…" : status?.hls_error ? "Retry adaptive stream" : "Enable adaptive streaming"}
        </button>}
        {status?.export && <a href={`${clip.url}/download`}>Download trimmed MP4</a>}
      </div>
      <div className="video-sync-status" aria-live="polite">
        {status?.sync && <small>
          {delay === 0 ? "No video delay" : `Video ${Math.abs(delay).toFixed(3)} s ${delay > 0 ? "behind" : "ahead"}`}
          {" · "}{status.sync.matched_edges} LED matches
        </small>}
        {running === "queued" && <small>Video processing queued…</small>}
        {running === "sync" && <small>Aligning LED flashes…</small>}
        {running === "export" && <small>Exporting synchronized clip…</small>}
        {running === "hls" && <small>Building adaptive stream (up to 1080p)…</small>}
        {running === "playback" && <small>Preparing a smaller 720p playback copy. The uploaded original stays intact.</small>}
        {status?.hls_ready && <small>
          {useOriginal
            ? "Playing original source file"
            : `Adaptive stream ready${selectedLevel === -1 && activeLevelLabel ? ` · Auto (${activeLevelLabel})` : ""}`}
        </small>}
        {!status?.hls_ready && status?.playback_ready && <small>Using 720p fallback until adaptive stream is ready</small>}
        {(requestError || status?.error) && <small className="video-sync-error">{requestError || status?.error}</small>}
      </div>
    </div>
    <div className="video-stage" onClick={onTogglePlayback}>
      <video key={source ?? "loading"} ref={videoRef} muted={muted} playsInline
        preload={usingHls || status?.playback_ready ? "auto" : "metadata"} hidden={!visible}
        onPause={() => { setBuffering(false); onVideoClockActive(false); }}
        onWaiting={() => setBuffering(true)}
        onStalled={() => setBuffering(true)}
        onPlaying={() => setBuffering(false)}
        onCanPlay={() => setBuffering(false)}
        onSeeked={() => setBuffering(false)}
        onLoadedMetadata={event => {
          const length = event.currentTarget.duration;
          setDuration(Number.isFinite(length) ? length : null);
        }}
        onError={() => setMediaError(true)} />
      {visible && buffering && playing && <div className="video-buffering" role="status">Buffering…</div>}
      {!visible && <div className="black-frame">
        {mediaError ? "Video could not be loaded" : loading ? "Loading video…" : videoTime < 0 ? "Video has not started" : "Video ended"}
      </div>}
    </div>
  </section>;
}
