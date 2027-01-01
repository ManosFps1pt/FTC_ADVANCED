import type { JointAngles } from "./robot-animation";
import { useEffect, useRef, useState } from "react";
import { dragCamera, FieldRenderer, loadFieldMeshes, zoomCamera, type FieldCamera, type Pose } from "./field-scene";

export function FieldMap3D({ pose, camera, setCamera, compact = false, channel, angles, width, setWidth }: {
  angles?: JointAngles; pose: Pose | null; camera: FieldCamera; setCamera: (camera: FieldCamera) => void; compact?: boolean; channel?: string;
  width?: number; setWidth?: (width: number) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const renderer = useRef<FieldRenderer | null>(null);
  const latest = useRef({ camera, pose, angles });
  latest.current = { camera, pose, angles };
  const drag = useRef<{ x: number; y: number; pan: boolean } | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    const element = canvas.current!;
    const initialize = () => {
      void loadFieldMeshes().then(meshes => {
        if (!active) return;
        renderer.current?.dispose();
        renderer.current = new FieldRenderer(element, meshes);
        setError(""); setReady(true);
      }).catch(e => { if (active) setError(String(e)); });
    };
    initialize();
    const lost = (e: Event) => { e.preventDefault(); renderer.current = null; setReady(false); setError("Graphics context lost. Waiting for recovery."); };
    element.addEventListener("webglcontextlost", lost);
    element.addEventListener("webglcontextrestored", initialize);
    return () => {
      active = false; renderer.current?.dispose(); renderer.current = null;
      element.removeEventListener("webglcontextlost", lost);
      element.removeEventListener("webglcontextrestored", initialize);
    };
  }, []);
  useEffect(() => {
    const element = canvas.current!;
    const resize = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 1.5);
      const w = Math.max(1, Math.round(element.clientWidth * ratio));
      const h = Math.max(1, Math.round(element.clientHeight * ratio));
      if (element.width !== w || element.height !== h) { element.width = w; element.height = h; }
      renderer.current?.render(latest.current.camera, latest.current.pose, latest.current.angles);
    };
    const observer = new ResizeObserver(resize); observer.observe(element); resize();
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? element.clientHeight : 1);
      setCamera(zoomCamera(latest.current.camera, delta));
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => { observer.disconnect(); element.removeEventListener("wheel", wheel); };
  }, [setCamera]);
  useEffect(() => { if (ready) renderer.current?.render(camera, pose, angles); }, [ready, camera, pose, angles]);
  return <section className={`field-map panel replay-field-v2 ${compact ? "theater-map" : ""}`}
    style={compact && width ? { width: `${width * 100}vw` } : undefined}>
    <div className="field-map-heading"><div><p className="eyebrow">Localization v2</p><h2>3D field</h2></div>
      <div className="field-camera-actions">
        <button type="button" onClick={() => setCamera({ yaw: -Math.PI / 2, elevation: Math.PI / 3.8, zoom: 1, x: 72, y: 72 })}>Reset view</button>
        {!compact && <button type="button" onClick={() => {
          const url = URL.createObjectURL(new Blob([JSON.stringify(camera, null, 2)], { type: "application/json" }));
          const a = document.createElement("a"); a.href = url; a.download = "field-camera.json"; a.click();
          window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        }}>Save camera</button>}
      </div></div>
    <canvas ref={canvas} aria-label="Interactive 3D field. Right-drag to orbit, left-drag to pan, scroll to zoom."
      onContextMenu={e => e.preventDefault()}
      onPointerDown={e => { if (e.button !== 0 && e.button !== 2) return; e.currentTarget.setPointerCapture(e.pointerId); drag.current = { x: e.clientX, y: e.clientY, pan: e.button === 0 }; }}
      onPointerMove={e => { if (!drag.current) return; const d = drag.current;
        setCamera(dragCamera(latest.current.camera, e.clientX - d.x, e.clientY - d.y, d.pan));
        drag.current = { ...d, x: e.clientX, y: e.clientY }; }}
      onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }} onLostPointerCapture={() => { drag.current = null; }} />
    <p className="field-map-signal">{error || (pose ? `X ${pose.x.toFixed(1)} · Y ${pose.y.toFixed(1)} in · ${(pose.headingRad * 180 / Math.PI).toFixed(1)}°` : "Pose unavailable")}
      {!compact && channel && ` · ${channel}`}</p>
    {!compact && <small>Right-drag to orbit · Left-drag to pan · Scroll to zoom</small>}
    {compact && setWidth && <button type="button" className="field-resize" aria-label="Resize 3D field"
      onPointerDown={e => { e.currentTarget.setPointerCapture(e.pointerId); }}
      onPointerMove={e => { if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        const right = e.currentTarget.parentElement!.getBoundingClientRect().right;
        setWidth(Math.max(.16, Math.min(.65, (right - e.clientX) / window.innerWidth)));
      } }} onPointerUp={e => e.currentTarget.releasePointerCapture(e.pointerId)} />}
  </section>;
}
