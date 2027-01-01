import { useEffect, useRef, useState } from "react";

export function LocalReplayImport({ onImport }: { onImport: (bundle: unknown, video: File, delay: number) => void }) {
  const [bundle, setBundle] = useState<File | null>(null);
  const [video, setVideo] = useState<File | null>(null);
  const [delay, setDelay] = useState("0");
  const [error, setError] = useState("");
  async function open() {
    if (!bundle || !video) return;
    try {
      const data = JSON.parse(await bundle.text());
      if (!Array.isArray(data.snapshots) || !Array.isArray(data.catalog?.signals)) throw new Error("Choose an Oracle recording bundle with snapshots and a catalog.");
      const seconds = Number(delay);
      if (!Number.isFinite(seconds)) throw new Error("Enter a valid video delay.");
      onImport(data, video, seconds); setError("");
    } catch (e) { setError(e instanceof Error ? e.message : "Could not read the bundle."); }
  }
  return <section className="panel local-replay-import">
    <h2>Open local replay</h2>
    <label>Recording bundle <input type="file" accept=".json,application/json" onChange={e => setBundle(e.target.files?.[0] ?? null)} /></label>
    <label>Original video <input type="file" accept="video/*,.mp4" onChange={e => setVideo(e.target.files?.[0] ?? null)} /></label>
    <label>Video delay in seconds <input type="number" step="any" value={delay} onChange={e => setDelay(e.target.value)} /></label>
    <button disabled={!bundle || !video} onClick={() => void open()}>Open replay</button>
    {error && <p role="alert">{error}</p>}
  </section>;
}

export function LocalReplayVideo({ url, delay, seconds, playing, seekVersion, muted = true, onTogglePlayback }: {
  url: string; delay: number; seconds: number; playing: boolean; seekVersion: number;
  muted?: boolean; onTogglePlayback?: () => void;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const v = ref.current;
    if (!v) return;
    const target = seconds + delay;
    if (v.readyState < 1) return;
    if (target < 0 || target >= v.duration) { v.pause(); return; }
    if (Math.abs(v.currentTime - target) > (playing ? .15 : .025)) v.currentTime = target;
    if (playing && v.paused) void v.play().catch(() => undefined);
    if (!playing) v.pause();
  }, [seconds, delay, playing, seekVersion]);
  return <section className="replay-video panel"><div className="replay-video-header"><div className="video-heading"><strong>Local video</strong></div></div>
    <div className="video-stage" onClick={onTogglePlayback}><video ref={ref} src={url} playsInline muted={muted} /></div></section>;
}
