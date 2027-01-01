import { type ReactNode, useEffect, useRef, useState } from "react";
import { exportTheater, type TheaterExportOptions } from "./theater-export";
import { ORIGINAL_QUALITY, type VideoQualityState } from "./ReplayVideo";
import { HomeLogo } from "./HomeLogo";

const OVERLAYS = { lights: "RGB lights", motors: "Motor telemetry", gamepads: "Gamepads", graphs: "Graphs", map: "Position map" };
export type Overlay = keyof typeof OVERLAYS;
type OverlaySettings = Record<Overlay, boolean>;
const SETTINGS_KEY = "ftc.replay.theater.overlays";
const defaults: OverlaySettings = { lights: true, motors: true, gamepads: true, graphs: true, map: true };

export function useReplayOverlays() {
  const [overlays, setOverlays] = useState<OverlaySettings>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "null");
      return {
        lights: typeof saved?.lights === "boolean" ? saved.lights : true,
        motors: typeof saved?.motors === "boolean" ? saved.motors : true,
        gamepads: typeof saved?.gamepads === "boolean" ? saved.gamepads : true,
        graphs: typeof saved?.graphs === "boolean" ? saved.graphs : true,
        map: typeof saved?.map === "boolean" ? saved.map : true,
      };
    } catch {
      return defaults;
    }
  });
  useEffect(() => {
    try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(overlays)); } catch { /* Settings are optional. */ }
  }, [overlays]);
  const toggleOverlay = (key: Overlay) => setOverlays(previous => ({ ...previous, [key]: !previous[key] }));
  return { overlays, toggleOverlay };
}

export function TheaterHeader({ sessionId, title, overlays, toggleOverlay, tracePicker, onLeave, exportOptions, videoQuality, robotSettings }: {
  sessionId: string | null;
  title: string;
  overlays: OverlaySettings;
  toggleOverlay: (key: Overlay) => void;
  tracePicker: ReactNode;
  robotSettings: ReactNode;
  onLeave: () => void;
  exportOptions: TheaterExportOptions;
  videoQuality?: VideoQualityState | null;
}) {
  const activeLabel = videoQuality?.levels.find(item => item.index === videoQuality.active)?.label;
  const settings = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const close = (event: PointerEvent) => {
      if (settings.current?.open && !settings.current.contains(event.target as Node)) settings.current.open = false;
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, []);
  return <header className="theater-header">
    <div className="theater-title"><HomeLogo /><h1>{title}</h1></div>
    <div className="theater-header-actions">
      {videoQuality && (videoQuality.levels.length > 0 || videoQuality.hlsReady) && <select className="theater-quality"
        aria-label="Stream quality" value={videoQuality.selected}
        onChange={event => videoQuality.setSelected(Number(event.target.value))}>
        <option value={-1}>{videoQuality.selected !== ORIGINAL_QUALITY && activeLabel ? `Auto (${activeLabel})` : "Auto"}</option>
        {videoQuality.levels.map(level => <option key={level.index} value={level.index}>{level.label}</option>)}
        <option value={ORIGINAL_QUALITY}>Original</option>
      </select>}
      <TheaterExport sessionId={sessionId} options={exportOptions} />
      <details className="theater-settings" ref={settings}>
        <summary>Overlays</summary>
        <div className="theater-settings-panel">
          <fieldset><legend>Show on video</legend>
            {(Object.keys(OVERLAYS) as Overlay[]).map(key => <label key={key}>
              <input type="checkbox" checked={overlays[key]} onChange={() => toggleOverlay(key)} />{OVERLAYS[key]}
            </label>)}
          </fieldset>
          {robotSettings}
          <fieldset><legend>Graph signals</legend>{tracePicker}</fieldset>
        </div>
      </details>
      <button type="button" onClick={onLeave}>Console view</button>
    </div>
  </header>;
}

function TheaterExport({ sessionId, options }: { sessionId: string | null; options: TheaterExportOptions }) {
  const [progress, setProgress] = useState<number | null>(null);
  const [result, setResult] = useState<{ url: string; name: string } | null>(null);
  const [error, setError] = useState("");
  const controller = useRef<AbortController | null>(null);
  const resultUrl = useRef<string | null>(null);
  useEffect(() => () => {
    controller.current?.abort();
    if (resultUrl.current) URL.revokeObjectURL(resultUrl.current);
  }, []);
  const startOrCancel = async () => {
    if (controller.current) { controller.current.abort(); return; }
    if (!sessionId) return;
    if (resultUrl.current) URL.revokeObjectURL(resultUrl.current);
    resultUrl.current = null; setResult(null); setError(""); setProgress(0);
    const abort = new AbortController(); controller.current = abort;
    try {
      const blob = await exportTheater(options, abort.signal, setProgress);
      const url = URL.createObjectURL(blob); resultUrl.current = url;
      setResult({ url, name: `${options.title.replace(/[<>:"/\\|?*]/g, "_") || "Replay"} - 3D replay.mp4` });
    } catch (e) {
      if (!abort.signal.aborted) setError(e instanceof Error ? e.message : "Video export failed.");
    } finally { controller.current = null; setProgress(null); }
  };
  return <div className="theater-export">
    <button type="button" onClick={() => void startOrCancel()}>
      {progress !== null ? `Cancel · ${progress}%` : "Export MP4"}
    </button>
    {(result || error) && <div className="theater-export-result" role={error ? "alert" : "status"}>
      {error || (result && <a href={result.url} download={result.name}>Download MP4</a>)}
    </div>}
  </div>;
}

export function TheaterControls({ timeLabel, position, duration, playing, togglePlayback, seek, scrubber }: {
  timeLabel: string;
  position: number;
  duration: number;
  playing: boolean;
  togglePlayback: () => void;
  seek: (seconds: number) => void;
  scrubber: ReactNode;
}) {
  const [fullscreen, setFullscreen] = useState(Boolean(document.fullscreenElement));
  useEffect(() => {
    const update = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", update);
    return () => document.removeEventListener("fullscreenchange", update);
  }, []);

  return <section className="theater-controls" aria-label="Video playback">
    {scrubber}
    <div className="theater-control-row">
      <button type="button" className="theater-play" onClick={togglePlayback}>{playing ? "Pause" : "Play"}</button>
      <button type="button" aria-label="Back five seconds" onClick={() => seek(position - 5)}>−5 s</button>
      <button type="button" aria-label="Forward five seconds" onClick={() => seek(position + 5)}>+5 s</button>
      <span>{timeLabel}</span>
      {document.fullscreenEnabled && <button type="button" className="theater-fullscreen" onClick={event => {
        if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
        else void event.currentTarget.closest(".replay-theater")?.requestFullscreen().catch(() => undefined);
      }}>{fullscreen ? "Exit fullscreen" : "Fullscreen"}</button>}
    </div>
  </section>;
}
