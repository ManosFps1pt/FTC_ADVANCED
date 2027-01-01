"""Software renderer for the replay field meshes used by the browser viewer."""
from __future__ import annotations

import bisect
import json
import math
from pathlib import Path
import numpy as np
import cv2

MESH_DIR = Path(__file__).resolve().parents[1] / "recording_viewer/frontend/public/replay-scene"
DEFAULT_CAMERA = dict(yaw=-math.pi/2, elevation=math.pi/3.8, zoom=1, x=72, y=72)


def camera_settings(path=None):
    camera = DEFAULT_CAMERA.copy()
    if path:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        for key in camera:
            if key in raw and isinstance(raw[key], (int, float)) and math.isfinite(raw[key]):
                camera[key] = raw[key]
    camera["zoom"] = max(.35, min(8, camera["zoom"]))
    camera["elevation"] = max(.12, min(1.55, camera["elevation"]))
    return camera


def interpolate_pose(times, snapshots, signal, t):
    if not signal or not times:
        return None
    i = bisect.bisect_right(times, t)
    if not i:
        return None
    def parse(s):
        p = (s.get("values") or {}).get(signal)
        if not isinstance(p, dict):
            return None
        try:
            v = tuple(float(p[k]) for k in ("x", "y", "headingRad"))
            return v if all(math.isfinite(x) for x in v) else None
        except (KeyError, ValueError, TypeError):
            return None
    a = parse(snapshots[i-1])
    if not a:
        return None
    if t == times[i-1]:
        return a
    b = parse(snapshots[i]) if i < len(times) else None
    dt = times[i]-times[i-1] if i < len(times) else math.inf
    if not b or dt <= 0 or dt > .5:
        return a if t-times[i-1] <= .25 else None
    f = max(0, min(1, (t-times[i-1])/dt))
    delta = math.atan2(math.sin(b[2]-a[2]), math.cos(b[2]-a[2]))
    return (a[0]+(b[0]-a[0])*f, a[1]+(b[1]-a[1])*f, a[2]+delta*f)


class FieldScene:
    def __init__(self, camera, width=480, height=340):
        self.camera, self.width, self.height = camera, width, height
        self.mesh = {n: np.fromfile(MESH_DIR / (n+".bin"), dtype="<f4").reshape(-1, 3, 7)
                     for n in ("field", "glass", "robot")}
        yaw, el = camera["yaw"], camera["elevation"]
        cy, sy, ce, se = math.cos(yaw), math.sin(yaw), math.cos(el), math.sin(el)
        self.axes = np.array([[-sy, cy, 0], [-cy*se, -sy*se, ce], [cy*ce, sy*ce, se]]).T
        aspect = width/height
        self.span = max(210, 210/aspect)/camera["zoom"]
        self.center = np.array([camera["x"], camera["y"], 0])
        self.base = np.full((height, width, 3), (28, 20, 14), dtype=np.uint8)
        self.draw(self.base, self.mesh["field"])
        self.draw(self.base, self.mesh["glass"], transparent=True)

    def draw(self, image, mesh, transparent=False):
        if not len(mesh):
            return
        coords = (mesh[:, :, :3] - self.center) @ self.axes
        xy = coords[:, :, :2].copy()
        xy[:, :, 0] = (xy[:, :, 0]/self.span/self.width*self.height + .5)*self.width
        xy[:, :, 1] = (.5 - xy[:, :, 1]/self.span)*self.height
        order = np.argsort(coords[:, :, 2].mean(axis=1))
        layer = np.zeros_like(image) if transparent else image
        alpha = np.zeros(image.shape[:2], dtype=np.uint8) if transparent else None
        for i in order:
            pts = np.rint(xy[i]).astype(np.int32)
            if np.all(pts[:, 0] < 0) or np.all(pts[:, 0] >= self.width) or np.all(pts[:, 1] < 0) or np.all(pts[:, 1] >= self.height):
                continue
            rgb = mesh[i, 0, 3:6]
            color = tuple(int(v) for v in np.clip(rgb[::-1]*255, 0, 255))
            cv2.fillConvexPoly(layer, pts, color, lineType=cv2.LINE_AA)
            if alpha is not None:
                cv2.fillConvexPoly(alpha, pts, int(mesh[i, 0, 6]*255), lineType=cv2.LINE_AA)
        if alpha is not None:
            a = alpha[:, :, None].astype(np.float32)/255
            image[:] = (layer*a + image*(1-a)).astype(np.uint8)

    def draw_robot(self, image, mesh):
        # The robot has many overlapping parts. Interpolate depth per pixel so
        # nearby faces correctly cover distant faces even in close-up views.
        coords = (mesh[:, :, :3] - self.center) @ self.axes
        xy = coords[:, :, :2].copy()
        xy[:, :, 0] = xy[:, :, 0] * self.height / self.span + self.width / 2
        xy[:, :, 1] = self.height / 2 - xy[:, :, 1] * self.height / self.span
        depth = np.full((self.height, self.width), -np.inf, dtype=np.float32)
        for tri, z, color in zip(xy, coords[:, :, 2], mesh[:, 0, 3:6]):
            x0 = max(0, int(math.floor(tri[:, 0].min())))
            x1 = min(self.width-1, int(math.ceil(tri[:, 0].max())))
            y0 = max(0, int(math.floor(tri[:, 1].min())))
            y1 = min(self.height-1, int(math.ceil(tri[:, 1].max())))
            if x1 < x0 or y1 < y0:
                continue
            (ax, ay), (bx, by), (cx, cy) = tri
            den = (by-cy)*(ax-cx) + (cx-bx)*(ay-cy)
            if abs(den) < 1e-8:
                continue
            yy, xx = np.ogrid[y0:y1+1, x0:x1+1]
            a = ((by-cy)*(xx-cx) + (cx-bx)*(yy-cy))/den
            b = ((cy-ay)*(xx-cx) + (ax-cx)*(yy-cy))/den
            c = 1-a-b
            d = a*z[0]+b*z[1]+c*z[2]
            region = depth[y0:y1+1, x0:x1+1]
            mask = (a >= 0) & (b >= 0) & (c >= 0) & (d > region)
            region[mask] = d[mask]
            image[y0:y1+1, x0:x1+1][mask] = np.clip(color[::-1]*255, 0, 255).astype(np.uint8)

    def render(self, pose):
        image = self.base.copy()
        if pose is not None:
            mesh = self.mesh["robot"].copy()
            x, y, heading = pose
            c, s = math.cos(heading), math.sin(heading)
            mesh[:, :, :2] = mesh[:, :, :2] @ np.array([[c,s],[-s,c]]) + [x,y]
            self.draw_robot(image, mesh)
        return image
