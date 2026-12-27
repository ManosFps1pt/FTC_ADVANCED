import { type ReactNode, useEffect, useRef, useState } from "react";
import type { TheaterExportOptions } from "./theater-export";
import { ORIGINAL_QUALITY, type VideoQualityState } from "./ReplayVideo";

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

export function TheaterHeader({ sessionId, title, overlays, toggleOverlay, tracePicker, onLeave, exportOptions, videoQuality }: {
  sessionId: string | null;
  title: string;
  overlays: OverlaySettings;
  toggleOverlay: (key: Overlay) => void;
  tracePicker: ReactNode;
  onLeave: () => void;
  exportOptions: TheaterExportOptions;
  videoQuality?: VideoQualityState | null;
}) {
  const activeLabel = videoQuality?.levels.find(item => item.index === videoQuality.active)?.label;
  return <header className="theater-header">
    <h1>{title}</h1>
    <div className="theater-header-actions">
      {videoQuality && (videoQuality.levels.length > 0 || videoQuality.hlsReady) && <select className="theater-quality"
        aria-label="Stream quality" value={videoQuality.selected}
        onChange={event => videoQuality.setSelected(Number(event.target.value))}>
        <option value={-1}>{videoQuality.selected !== ORIGINAL_QUALITY && activeLabel ? `Auto (${activeLabel})` : "Auto"}</option>
        {videoQuality.levels.map(level => <option key={level.index} value={level.index}>{level.label}</option>)}
        <option value={ORIGINAL_QUALITY}>Original</option>
      </select>}
      <TheaterExport sessionId={sessionId} options={exportOptions} />
      <details className="theater-settings">
        <summary>Overlays</summary>
        <div className="theater-settings-panel">
          <fieldset><legend>Show on video</legend>
            {(Object.keys(OVERLAYS) as Overlay[]).map(key => <label key={key}>
              <input type="checkbox" checked={overlays[key]} onChange={() => toggleOverlay(key)} />{OVERLAYS[key]}
            </label>)}
          </fieldset>
          <fieldset><legend>Graph signals</legend>{tracePicker}</fieldset>
        </div>
      </details>
      <button type="button" onClick={onLeave}>Console view</button>
    </div>
  </header>;
}

type ExportStatus = {
  status: "idle" | "running" | "done" | "error" | "cancelled";
  progress: number | null;
  error: string;
  filename: string;
  available: boolean;
};

function TheaterExport({ sessionId, options }: { sessionId: string | null; options: TheaterExportOptions }) {
  const [state, setState] = useState<ExportStatus>({ status: "idle", progress: null, error: "", filename: "", available: false });

  useEffect(() => {
    if (!sessionId) return;
    let active = true;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const res = await fetch(`/api/recordings/${encodeURIComponent(sessionId)}/export`, { cache: "no-store" });
        if (!res.ok) return;
        const data = await res.json() as ExportStatus;
        if (!active) return;
        setState(data);
        if (data.status === "running") {
          timer = window.setTimeout(() => void poll(), 1000);
        }
      } catch {
        // ignore transient poll errors
      }
    };
    void poll();
    return () => { active = false; if (timer) window.clearTimeout(timer); };
  }, [sessionId]);

  const startOrCancel = async () => {
    if (!sessionId) return;
    if (state.status === "running") {
      const res = await fetch(`/api/recordings/${encodeURIComponent(sessionId)}/export/cancel`, { method: "POST" });
      if (res.ok) setState(await res.json() as ExportStatus);
      return;
    }
    const params = new URLSearchParams({
      delay: String(Math.max(0, options.delay)),
      duration: String(options.duration),
      title: options.title,
    });
    const res = await fetch(`/api/recordings/${encodeURIComponent(sessionId)}/export?${params.toString()}`, { method: "POST" });
    if (res.ok) {
      const data = await res.json() as ExportStatus;
      setState(data);
      if (data.status === "running") {
        const poll = async () => {
          const r = await fetch(`/api/recordings/${encodeURIComponent(sessionId)}/export`, { cache: "no-store" });
          if (!r.ok) return;
          const d = await r.json() as ExportStatus;
          setState(d);
          if (d.status === "running") window.setTimeout(() => void poll(), 1000);
        };
        window.setTimeout(() => void poll(), 1000);
      }
    }
  };

  const remove = async () => {
    if (!sessionId) return;
    const res = await fetch(`/api/recordings/${encodeURIComponent(sessionId)}/export`, { method: "DELETE" });
    if (res.ok) setState(await res.json() as ExportStatus);
  };

  const downloadUrl = sessionId ? `/api/recordings/${encodeURIComponent(sessionId)}/export/download` : "#";

  return <div className="theater-export">
    <button type="button" onClick={() => void startOrCancel()} aria-label={state.status === "running" ? "Cancel video export" : undefined}>
      {state.status === "running" ? `Cancel · ${state.progress ?? 0}%` : "Export MP4"}
    </button>
    {(state.available || state.error) && <div className="theater-export-result" role={state.error ? "alert" : "status"}>
      {state.error || (state.available && <>
        <a href={downloadUrl} download={state.filename || "export.mp4"}>Download MP4</a>
        {" "}
        <button type="button" onClick={() => void remove()}>Delete</button>
      </>)}
    </div>}
  </div>;
}

export function TheaterControls({ timeLabel, position, duration, playing, togglePlayback, seek, markerRail, scrubber }: {
  timeLabel: string;
  position: number;
  duration: number;
  playing: boolean;
  togglePlayback: () => void;
  seek: (seconds: number) => void;
  markerRail?: ReactNode;
  scrubber: ReactNode;
}) {
  const [fullscreen, setFullscreen] = useState(Boolean(document.fullscreenElement));
  useEffect(() => {
    const update = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", update);
    return () => document.removeEventListener("fullscreenchange", update);
  }, []);

  return <section className="theater-controls" aria-label="Video playback">
    <input type="range" aria-label="Replay position" min={0} max={duration} step="0.001"
      value={position} onChange={event => seek(Number(event.target.value))} />
    {markerRail}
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
