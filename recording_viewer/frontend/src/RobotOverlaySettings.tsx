import { useEffect, useState } from "react";
import { JOINT_ROLES, ROLE_LABELS, type Bindings, type JointRole } from "./robot-animation";

type Signal = { id: string; label: string; valueType: string; unit?: string };
export const OVERLAY_KEYS = ["field", "motors", "lights", "gamepads", "graphs", "controls"] as const;
export type OverlayKey = typeof OVERLAY_KEYS[number];
export type OverlayOpacities = Partial<Record<OverlayKey, number>>;
type Preferences = { enabled: boolean; bindings: Bindings; opacity: number; opacities?: OverlayOpacities; fieldWidth?: number };
const defaults: Preferences = { enabled: true, bindings: {}, opacity: .76 };
const key = "ftc.replay.robot-overlay.v3";
export function useRobotPreferences() {
  const [prefs, setPrefs] = useState<Preferences>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem(key) ?? "null");
      return raw ? { enabled: typeof raw.enabled === "boolean" ? raw.enabled : true,
        bindings: raw.bindings && typeof raw.bindings === "object" ? raw.bindings : {},
        opacity: Number.isFinite(raw.opacity) ? Math.max(.1, Math.min(1, raw.opacity)) : .76,
        opacities: raw.opacities && typeof raw.opacities === "object" ? raw.opacities : {},
        fieldWidth: Number.isFinite(raw.fieldWidth) ? Math.max(.16, Math.min(.65, raw.fieldWidth)) : .32 } : defaults;
    } catch { return defaults; }
  });
  useEffect(() => { try { localStorage.setItem(key, JSON.stringify(prefs)); } catch { /* Optional storage. */ } }, [prefs]);
  return { prefs, setPrefs };
}
export function RobotOverlaySettings({ signals, resolved, prefs, setPrefs }: {
  signals: Signal[]; resolved: Bindings; prefs: Preferences; setPrefs: (p: Preferences) => void;
}) {
  const selectable = signals.filter(s => ["float64","int64","boolean","enum","string"].includes(s.valueType));
  function bind(role: JointRole, id: string) {
    const bindings = { ...prefs.bindings };
    if (id === "") delete bindings[role]; else bindings[role] = id;
    setPrefs({ ...prefs, bindings });
  }
  return <>
    <fieldset><legend>Overlay appearance</legend>
      {OVERLAY_KEYS.map(key => <label key={key}>{({field: "3D field", motors: "Motors", lights: "RGB lights", gamepads: "Gamepads", graphs: "Graphs", controls: "Controls"})[key]} opacity {Math.round((prefs.opacities?.[key] ?? prefs.opacity)*100)}%
        <input type="range" min=".1" max="1" step=".01" value={prefs.opacities?.[key] ?? prefs.opacity}
          onChange={e => setPrefs({ ...prefs, opacities: { ...prefs.opacities, [key]: Number(e.target.value) } })} /></label>)}
    </fieldset>
    <fieldset className="robot-bindings"><legend>Robot animation</legend>
      <label><input type="checkbox" checked={prefs.enabled} onChange={e => setPrefs({ ...prefs, enabled: e.target.checked })} />Animate recorded joints</label>
      <small>Only recorded values drive motion. Choose a signal to override automatic matching.</small>
      {JOINT_ROLES.map(role => <label key={role}>{ROLE_LABELS[role]}
        <select value={prefs.bindings[role] ?? ""} onChange={e => bind(role, e.target.value)}>
          <option value="">Auto{resolved[role] ? ` · ${signals.find(s => s.id === resolved[role])?.label ?? resolved[role]}` : " · unavailable"}</option>
          <option value="-">Disabled</option>
          {selectable.map(s => <option key={s.id} value={s.id}>{s.label} · {s.id}</option>)}
        </select>
      </label>)}
      <button type="button" onClick={() => setPrefs({ ...prefs, bindings: {} })}>Reset signal mapping</button>
    </fieldset>
  </>;
}
