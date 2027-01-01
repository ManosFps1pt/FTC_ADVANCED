import type { Pose } from "./field-scene";

export const JOINT_ROLES = ["turret", "hood", "flower", "stopper", "shooter", "intake", "wheel_fl", "wheel_fr", "wheel_bl", "wheel_br"] as const;
export type JointRole = typeof JOINT_ROLES[number];
export type JointAngles = Partial<Record<JointRole, number>>;
export type Bindings = Partial<Record<JointRole, string>>;
// Match the mounting offset used by the live robot viewer.
export const TURRET_MOUNT_OFFSET_RAD = -120 * Math.PI / 180;
type Signal = { id: string; label: string; unit?: string; valueType: string; role?: string };
type Sample = { robotTimeNs: string; values: Record<string, unknown> };
export type RobotRigGroup = { name: string; parent: string | null; pivot: number[]; axis: number[];
  role: JointRole | null; coupled: string | null; ratio: number; start: number; count: number };
export const ROLE_LABELS: Record<JointRole, string> = {
  turret: "Turret angle", hood: "Hood angle", flower: "Flower state", stopper: "Gate / stopper",
  shooter: "Shooter speed", intake: "Intake speed", wheel_fl: "Front left wheel",
  wheel_fr: "Front right wheel", wheel_bl: "Back left wheel", wheel_br: "Back right wheel"
};

const patterns: Record<JointRole, RegExp> = {
  turret: /turret/, hood: /hood/, flower: /flower/, stopper: /stopper|gate/,
  shooter: /shooter|flywheel/, intake: /intake/,
  wheel_fl: /front.?left|fl\b/, wheel_fr: /front.?right|fr\b/,
  wheel_bl: /back.?left|rear.?left|bl\b/, wheel_br: /back.?right|rear.?right|br\b/
};
const spinning = new Set<JointRole>(["shooter", "intake", "wheel_fl", "wheel_fr", "wheel_bl", "wheel_br"]);
function pickSignal(role: JointRole, signals: Signal[]) {
  return signals.map(s => {
    const name = `${s.id} ${s.label}`.toLowerCase();
    if (!patterns[role].test(name) || /current|amp|watt|error|voltage|valid|encoderposition/.test(name)) return { s, score: -1 };
    const rate = spinning.has(role);
    let score = rate
      ? (/measured.*rpm|velocity|speed/.test(name) ? 5 : /rpm/.test(name) ? 4 : /applied.*power/.test(name) ? 3 : /command.*power|power/.test(name) ? 2 : 0)
      : (/angle|degree|radian|position|state|open|target|servo/.test(name) ? 3 : 1);
    if (s.role === "measured") score++;
    if (s.role === "target" || s.role === "command") score -= 1;
    return { s, score };
  }).filter(x => x.score > 0).sort((a,b) => b.score-a.score)[0]?.s;
}
export function resolveBindings(signals: Signal[], overrides: Bindings): Bindings {
  const result: Bindings = {};
  for (const role of JOINT_ROLES) {
    if (overrides[role] === "-") continue;
    const signal = overrides[role] ? signals.find(s => s.id === overrides[role]) : pickSignal(role, signals);
    if (signal) result[role] = signal.id;
  }
  return result;
}
function numericValue(raw: unknown, role: JointRole, signal: Signal): number | null {
  if (typeof raw === "boolean") {
    if (role === "flower") return raw ? 80*Math.PI/180 : 0;
    if (role === "stopper") return raw ? 50*Math.PI/180 : 0;
    return spinning.has(role) ? (raw ? 1 : 0) : null;
  }
  if (typeof raw === "string" && !Number.isFinite(Number(raw))) {
    if (role === "flower" || role === "stopper") {
      if (/^(open|opened|up|extended|on|active)$/i.test(raw)) return (role === "flower" ? 80 : 50)*Math.PI/180;
      if (/^(closed|close|down|retracted|off|idle)$/i.test(raw)) return 0;
    }
    return null;
  }
  if (raw === null || raw === undefined || raw === "") return null;
  const n = Number(raw);
  if (!Number.isFinite(n)) return null;
  const unit = (signal.unit ?? "").toLowerCase();
  if (spinning.has(role)) {
    // Limit visual spin to keep the direction legible at normal video rates.
    if (/rpm|rev\/min/.test(unit + " " + signal.id.toLowerCase())) return Math.max(-2, Math.min(2, n/60))*2*Math.PI;
    if (/power|normalized|norm/.test(unit + " " + signal.id.toLowerCase()) && !/velocity/.test(signal.id.toLowerCase()))
      return Math.max(-1, Math.min(1, n))*4*Math.PI;
    return Math.max(-2, Math.min(2, n/1000))*2*Math.PI;
  }
  if (/rad/.test(unit)) return n;
  if (/normalized|servo|0.?1/.test(unit) && (role === "flower" || role === "stopper"))
    return Math.max(0, Math.min(1, n))*(role === "flower" ? 80 : 50)*Math.PI/180;
  return n*Math.PI/180;
}
type Point = { t: number; v: number; angle: number };
export type RobotTracks = Partial<Record<JointRole, Point[]>>;
export function buildRobotTracks(samples: Sample[], signals: Signal[], bindings: Bindings): RobotTracks {
  const tracks: RobotTracks = {};
  for (const role of JOINT_ROLES) {
    const signal = signals.find(s => s.id === bindings[role]);
    if (!signal) continue;
    const points: Point[] = [];
    for (const sample of samples) {
      const v = numericValue(sample.values[signal.id], role, signal);
      if (v === null) continue;
      const t = Number(sample.robotTimeNs)/1e9;
      const prev = points.at(-1);
      const dt = prev ? t-prev.t : 0;
      const angle = prev ? prev.angle + (spinning.has(role) && dt > 0 && dt <= .5 ? (prev.v+v)*.5*dt : 0) : 0;
      points.push({ t, v, angle });
    }
    tracks[role] = points;
  }
  return tracks;
}
export function robotAnglesAt(tracks: RobotTracks, timeNs: number): JointAngles {
  const t = timeNs/1e9, result: JointAngles = {};
  for (const role of JOINT_ROLES) {
    const points = tracks[role];
    if (!points?.length) continue;
    let lo = 0, hi = points.length;
    while (lo < hi) { const m = (lo+hi) >>> 1; if (points[m].t <= t) lo=m+1; else hi=m; }
    if (!lo) continue;
    const a=points[lo-1], b=points[lo];
    if (t-a.t > .25 && (!b || b.t-a.t > .5)) continue;
    const f = b && b.t > a.t && b.t-a.t <= .5 ? Math.max(0, Math.min(1, (t-a.t)/(b.t-a.t))) : 0;
    if (spinning.has(role)) {
      const dt = f && b ? t-a.t : Math.min(.25, Math.max(0, t-a.t));
      const rate = f && b ? a.v+(b.v-a.v)*f : a.v;
      result[role] = a.angle + (a.v+rate)*.5*dt;
    } else {
      const delta = b ? (role === "turret" ? Math.atan2(Math.sin(b.v-a.v), Math.cos(b.v-a.v)) : b.v-a.v) : 0;
      result[role] = a.v + delta*f;
    }
  }
  return result;
}
type Mat = Float32Array;
function identity(): Mat { return new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]); }
function multiply(a: Mat, b: Mat): Mat {
  const out = new Float32Array(16);
  for (let col=0; col<4; col++) for (let row=0; row<4; row++)
    for (let k=0; k<4; k++) out[col*4+row] += a[k*4+row]*b[col*4+k];
  return out;
}
function rotation(p: number[], axis: number[], angle: number): Mat {
  const length = Math.hypot(...axis) || 1, [x,y,z] = axis.map(v => v/length);
  const c=Math.cos(angle), s=Math.sin(angle), d=1-c;
  const m = new Float32Array([
    c+x*x*d, y*x*d+z*s, z*x*d-y*s, 0,
    x*y*d-z*s, c+y*y*d, z*y*d+x*s, 0,
    x*z*d+y*s, y*z*d-x*s, c+z*z*d, 0, 0,0,0,1
  ]);
  for (let row=0; row<3; row++) m[12+row] = p[row] - (m[row]*p[0]+m[4+row]*p[1]+m[8+row]*p[2]);
  return m;
}
export function jointMatrices(groups: RobotRigGroup[], angles: JointAngles = {}): Mat[] {
  const byName = new Map(groups.map(g => [g.name,g])), done = new Map<string, Mat>();
  const angleFor = (g: RobotRigGroup, depth=0): number => {
    if (depth > 32) return 0;
    if (g.role === "turret") return (angles.turret ?? 0) + TURRET_MOUNT_OFFSET_RAD;
    if (g.role) return angles[g.role] ?? 0;
    const master = g.coupled && byName.get(g.coupled);
    return master ? angleFor(master, depth+1)*g.ratio : 0;
  };
  const matrix = (g: RobotRigGroup): Mat => {
    const cached=done.get(g.name); if (cached) return cached;
    const local=rotation(g.pivot, g.axis, angleFor(g));
    const parent=g.parent && byName.get(g.parent);
    const result=parent ? multiply(matrix(parent), local) : local;
    done.set(g.name,result); return result;
  };
  return groups.map(matrix);
}
