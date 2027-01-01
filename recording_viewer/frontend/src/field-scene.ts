import { jointMatrices, type JointAngles, type RobotRigGroup } from "./robot-animation";
export type Pose = { x: number; y: number; headingRad: number };
export type FieldCamera = { yaw: number; elevation: number; zoom: number; x: number; y: number };
export const DEFAULT_CAMERA: FieldCamera = { yaw: -Math.PI / 2, elevation: Math.PI / 3.8, zoom: 1, x: 72, y: 72 };
const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));
export function cameraFromStorage(): FieldCamera {
  try {
    const c = JSON.parse(localStorage.getItem("ftc.replay.field-camera.v2") ?? "null");
    if (c && Object.keys(DEFAULT_CAMERA).every(k => Number.isFinite(c[k])))
      return { yaw: c.yaw, elevation: clamp(c.elevation, .12, 1.55), zoom: clamp(c.zoom, .35, 8), x: c.x, y: c.y };
  } catch { /* Storage is optional. */ }
  return { ...DEFAULT_CAMERA };
}
export function interpolatePose(samples: { robotTimeNs: string; values: Record<string, unknown> }[], id: string | undefined, time: number): Pose | null {
  if (!id || !samples.length) return null;
  let lo = 0, hi = samples.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (Number(samples[mid].robotTimeNs) <= time) lo = mid + 1; else hi = mid;
  }
  const parse = (v: unknown): Pose | null => {
    if (!v || typeof v !== "object") return null;
    const p = v as Record<string, unknown>;
    return typeof p.x === "number" && Number.isFinite(p.x) && typeof p.y === "number" && Number.isFinite(p.y)
      && typeof p.headingRad === "number" && Number.isFinite(p.headingRad) ? p as Pose : null;
  };
  if (!lo) return null;
  const a = samples[lo - 1], p = parse(a.values[id]);
  if (!p) return null;
  const ta = Number(a.robotTimeNs);
  if (time === ta) return p;
  const b = samples[lo];
  if (!b) return time - ta <= 250e6 ? p : null;
  const tb = Number(b.robotTimeNs), q = parse(b.values[id]);
  if (!q || tb <= ta || tb - ta > 500e6) return time - ta <= 250e6 ? p : null;
  const t = clamp((time - ta) / (tb - ta), 0, 1);
  const delta = Math.atan2(Math.sin(q.headingRad - p.headingRad), Math.cos(q.headingRad - p.headingRad));
  return { x: p.x + (q.x - p.x) * t, y: p.y + (q.y - p.y) * t, headingRad: p.headingRad + delta * t };
}

type SceneAssets = { meshes: Float32Array[]; rig: RobotRigGroup[] };
let meshes: Promise<SceneAssets> | undefined;
export function loadFieldMeshes(): Promise<SceneAssets> {
  const base = `${import.meta.env.BASE_URL}replay-scene/`;
  if (!meshes) meshes = Promise.all([
    Promise.all(["field", "robot", "glass"].map(async name => {
      const response = await fetch(`${base}${name}.bin?v=3`);
      if (!response.ok) throw new Error("Could not load the 3D field");
      return new Float32Array(await response.arrayBuffer());
    })),
    fetch(`${base}robot-rig.json?v=3`).then(r => {
      if (!r.ok) throw new Error("Could not load the robot rig");
      return r.json() as Promise<RobotRigGroup[]>;
    })
  ]).then(([meshes, rig]) => ({ meshes, rig })).catch(error => { meshes = undefined; throw error; });
  return meshes;
}

const VERTEX = `
attribute vec3 aPosition;
attribute vec4 aColor;
uniform vec3 uRight;
uniform vec3 uUp;
uniform vec3 uEye;
uniform vec3 uCenter;
uniform vec2 uScale;
uniform vec3 uRobot;
uniform float uHeading;
uniform float uMoving;
uniform mat4 uJoint;
varying vec4 vColor;
void main() {
  vec3 p = aPosition;
  if (uMoving > 0.5) {
    p = (uJoint * vec4(p, 1.0)).xyz;
    float c = cos(uHeading), s = sin(uHeading);
    p = vec3(c*p.x-s*p.y, s*p.x+c*p.y, p.z) + uRobot;
  }
  p -= uCenter;
  gl_Position = vec4(dot(p,uRight)*uScale.x, dot(p,uUp)*uScale.y, -dot(p,uEye)/700.0, 1.0);
  vColor = aColor;
}`;
const FRAGMENT = `precision mediump float; varying vec4 vColor; void main() { gl_FragColor = vColor; }`;

export class FieldRenderer {
  private gl: WebGLRenderingContext;
  private program: WebGLProgram;
  private buffers: WebGLBuffer[];
  private counts: number[];
  private uniforms: Record<string, WebGLUniformLocation | null> = {};
  private position: number;
  private color: number;
  private rig: RobotRigGroup[];
  constructor(canvas: HTMLCanvasElement, assets: SceneAssets) {
    const data = assets.meshes;
    this.rig = assets.rig;
    const gl = canvas.getContext("webgl", { alpha: false, preserveDrawingBuffer: true, antialias: true });
    if (!gl) throw new Error("WebGL is unavailable in this browser.");
    this.gl = gl;
    const shader = (type: number, source: string) => {
      const sh = gl.createShader(type);
      if (!sh) throw new Error("Could not create field shader.");
      gl.shaderSource(sh, source); gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh) || "Field shader failed.");
      return sh;
    };
    const program = gl.createProgram();
    if (!program) throw new Error("Could not create field renderer.");
    const vs = shader(gl.VERTEX_SHADER, VERTEX), fs = shader(gl.FRAGMENT_SHADER, FRAGMENT);
    gl.attachShader(program, vs); gl.attachShader(program, fs); gl.linkProgram(program);
    gl.deleteShader(vs); gl.deleteShader(fs);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error("Could not link field renderer.");
    this.program = program;
    this.position = gl.getAttribLocation(program, "aPosition");
    this.color = gl.getAttribLocation(program, "aColor");
    for (const key of ["uRight","uUp","uEye","uCenter","uScale","uRobot","uHeading","uMoving","uJoint"])
      this.uniforms[key] = gl.getUniformLocation(program, key);
    this.buffers = data.map(array => {
      const buffer = gl.createBuffer();
      if (!buffer) throw new Error("Could not allocate field mesh.");
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, array, gl.STATIC_DRAW);
      return buffer;
    });
    this.counts = data.map(array => array.length / 7);
  }
  render(camera: FieldCamera, pose: Pose | null, angles: JointAngles = {}) {
    const gl = this.gl, u = this.uniforms;
    const canvas = gl.canvas, aspect = canvas.width / Math.max(1, canvas.height);
    const cy = Math.cos(camera.yaw), sy = Math.sin(camera.yaw);
    const ce = Math.cos(camera.elevation), se = Math.sin(camera.elevation);
    const span = Math.max(210, 210 / aspect) / camera.zoom;
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0.055, 0.08, 0.11, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.useProgram(this.program); gl.enable(gl.DEPTH_TEST); gl.depthMask(true); gl.disable(gl.BLEND);
    gl.uniform3f(u.uRight, -sy, cy, 0);
    gl.uniform3f(u.uUp, -cy*se, -sy*se, ce);
    gl.uniform3f(u.uEye, cy*ce, sy*ce, se);
    gl.uniform3f(u.uCenter, camera.x, camera.y, 0);
    gl.uniform2f(u.uScale, 2/(span*aspect), 2/span);
    gl.uniform3f(u.uRobot, pose?.x ?? 0, pose?.y ?? 0, 0);
    gl.uniform1f(u.uHeading, pose?.headingRad ?? 0);
    const draw = (i: number, moving: boolean) => {
      gl.uniform1f(u.uMoving, moving ? 1 : 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.buffers[i]);
      gl.enableVertexAttribArray(this.position); gl.vertexAttribPointer(this.position, 3, gl.FLOAT, false, 28, 0);
      gl.enableVertexAttribArray(this.color); gl.vertexAttribPointer(this.color, 4, gl.FLOAT, false, 28, 12);
      if (moving) {
        const matrices = jointMatrices(this.rig, angles);
        this.rig.forEach((group, index) => {
          if (!group.count) return;
          gl.uniformMatrix4fv(u.uJoint, false, matrices[index]);
          gl.drawArrays(gl.TRIANGLES, group.start, group.count);
        });
      } else gl.drawArrays(gl.TRIANGLES, 0, this.counts[i]);
    };
    draw(0, false);
    if (pose) draw(1, true);
    gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
    draw(2, false); gl.depthMask(true); gl.disable(gl.BLEND);
  }
  dispose() {
    this.buffers.forEach(b => this.gl.deleteBuffer(b));
    this.gl.deleteProgram(this.program);
  }
}

export function zoomCamera(c: FieldCamera, delta: number): FieldCamera {
  return { ...c, zoom: clamp(c.zoom * Math.exp(-delta * .001), .35, 8) };
}
export function dragCamera(c: FieldCamera, dx: number, dy: number, pan: boolean): FieldCamera {
  if (!pan) return { ...c, yaw: c.yaw - dx * .008, elevation: clamp(c.elevation + dy * .008, .12, 1.55) };
  const scale = 210 / (c.zoom * 500), cy = Math.cos(c.yaw), sy = Math.sin(c.yaw);
  return { ...c, x: c.x + (-sy*dx + cy*dy)*scale, y: c.y + (cy*dx + sy*dy)*scale };
}
