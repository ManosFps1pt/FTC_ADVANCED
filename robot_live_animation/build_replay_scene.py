"""Build the compact, flat-shaded replay meshes from the field GLB."""
from pathlib import Path
import json
import struct
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "recording_viewer/frontend/public/replay-scene"


def transform(node):
    if "matrix" in node:
        return np.array(node["matrix"]).reshape(4, 4).T
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    r = np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                  [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                  [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])
    m = np.eye(4)
    m[:3, :3] = r @ np.diag(node.get("scale", [1, 1, 1]))
    m[:3, 3] = node.get("translation", [0, 0, 0])
    return m


def pack_triangles(points, indices, color):
    tri = np.asarray(points, dtype=float)[np.asarray(indices).reshape(-1, 3)]
    normals = np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    normals /= np.maximum(lengths[:, None], 1e-12)
    light = np.array([-.35, -.45, .82])
    shade = .55 + .45 * np.abs(normals @ light)
    rgba = np.tile(np.asarray(color, dtype=float), (len(tri), 1))
    rgba[:, :3] *= shade[:, None]
    return np.concatenate([tri, np.repeat(rgba[:, None, :], 3, axis=1)], axis=2).astype("<f4").reshape(-1, 7)


def field():
    with (ROOT / "robot_live_animation/assets/field_lod_v2.glb").open("rb") as f:
        f.read(12)
        size, _ = struct.unpack("<II", f.read(8))
        doc = json.loads(f.read(size))
        size, _ = struct.unpack("<II", f.read(8))
        blob = f.read(size)
    def accessor(index):
        a = doc["accessors"][index]
        view = doc["bufferViews"][a["bufferView"]]
        dtype = {5120:"i1", 5121:"u1", 5122:"<i2", 5123:"<u2", 5125:"<u4", 5126:"<f4"}[a["componentType"]]
        count = {"SCALAR":1, "VEC2":2, "VEC3":3, "VEC4":4}[a["type"]]
        offset = view.get("byteOffset", 0) + a.get("byteOffset", 0)
        step = view.get("byteStride", np.dtype(dtype).itemsize * count)
        return np.ndarray((a["count"], count), dtype=dtype, buffer=blob, offset=offset,
                          strides=(step, np.dtype(dtype).itemsize))
    batches = [[], []]
    def visit(i, parent):
        node = doc["nodes"][i]
        matrix = parent @ transform(node)
        if "mesh" in node:
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                if prim.get("mode", 4) != 4:
                    continue
                pos = accessor(prim["attributes"]["POSITION"])
                pos = pos @ matrix[:3, :3].T + matrix[:3, 3]
                pos = np.column_stack((pos[:, 0]/.0254+72, -pos[:, 2]/.0254+72, pos[:, 1]/.0254))
                indices = accessor(prim["indices"]).reshape(-1) if "indices" in prim else np.arange(len(pos))
                mat = doc.get("materials", [{}])[prim.get("material", 0)]
                color = mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1,1,1,1])
                batches[int(color[3] < .99)].append(pack_triangles(pos, indices, color))
        for child in node.get("children", []):
            visit(child, matrix)
    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        visit(root, np.eye(4))
    return [np.concatenate(batch) if batch else np.empty((0, 7), dtype="<f4") for batch in batches]



if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    opaque, glass = field()
    for name, data in [("field", opaque), ("glass", glass)]:
        data.tofile(OUT / (name + ".bin"))
        print(name, len(data)//3, "triangles")
