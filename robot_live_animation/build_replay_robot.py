"""Build articulated replay meshes from the robot GLB and its rig metadata.

Requires NumPy. Each joint keeps its own material boundaries and rest-space
vertices so the browser can animate the original geometry.
"""
import json
import struct
import numpy as np
from build_replay_scene import ROOT, OUT, transform, pack_triangles


def replay_vector(v):
    return np.array([v[2], v[0], v[1]], dtype=float)


def build():
    with (ROOT / "robot_live_animation/assets/robot.glb").open("rb") as f:
        f.read(12)
        size, _ = struct.unpack("<II", f.read(8))
        doc = json.loads(f.read(size))
        size, _ = struct.unpack("<II", f.read(8))
        blob = f.read(size)
    rig = json.loads((ROOT / "robot_live_animation/assets/robot_rig.json").read_text())["links"]
    owners = {v["node"]: k for k, v in rig.items()}

    def accessor(index):
        a = doc["accessors"][index]
        view = doc["bufferViews"][a["bufferView"]]
        dtype = np.dtype({5121:"u1", 5123:"<u2", 5125:"<u4", 5126:"<f4"}[a["componentType"]])
        count = {"SCALAR":1, "VEC2":2, "VEC3":3, "VEC4":4}[a["type"]]
        return np.ndarray((a["count"], count), dtype=dtype, buffer=blob,
                          offset=view.get("byteOffset", 0)+a.get("byteOffset", 0),
                          strides=(view.get("byteStride", dtype.itemsize*count), dtype.itemsize))

    batches, pivots = {}, {}
    def visit(i, parent, owner):
        node = doc["nodes"][i]
        matrix = parent @ transform(node)
        if node.get("name") in owners:
            owner = owners[node["name"]]
            pivots[owner] = (replay_vector(matrix[:3, 3])/.0254).tolist()
        if "mesh" in node:
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                if prim.get("mode", 4) != 4:
                    continue
                pos = accessor(prim["attributes"]["POSITION"]) @ matrix[:3, :3].T + matrix[:3, 3]
                pos = np.column_stack((pos[:, 2], pos[:, 0], pos[:, 1])) / .0254
                idx = accessor(prim["indices"]).reshape(-1, 3) if "indices" in prim else np.arange(len(pos)).reshape(-1, 3)
                batches.setdefault((owner, prim.get("material", 0)), []).append((pos, idx))
        for child in node.get("children", []):
            visit(child, matrix, owner)

    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        visit(root, np.eye(4), "base")
    groups, meshes, offset = [], [], 0
    for owner in ["base", *rig]:
        pieces = []
        for (group, material), parts in batches.items():
            if group != owner:
                continue
            positions, faces, start = [], [], 0
            for pos, idx in parts:
                positions.append(pos); faces.append(idx.astype(np.int64)+start); start += len(pos)
            pos, idx = np.concatenate(positions), np.concatenate(faces)
            cells = np.rint(pos / (.006 / .0254)).astype(np.int64)
            _, inverse, counts = np.unique(cells, axis=0, return_inverse=True, return_counts=True)
            unique = np.zeros((len(counts), 3), dtype=np.float64)
            np.add.at(unique, inverse, pos)
            unique /= counts[:, None]
            idx = inverse[idx]
            idx = idx[(idx[:,0] != idx[:,1]) & (idx[:,1] != idx[:,2]) & (idx[:,0] != idx[:,2])]
            _, keep = np.unique(np.sort(idx, axis=1), axis=0, return_index=True)
            idx = idx[np.sort(keep)]
            mat = doc["materials"][material]
            color = mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1,1,1,1])
            pieces.append(pack_triangles(unique, idx, color))
        data = np.concatenate(pieces) if pieces else np.empty((0, 7), dtype="<f4")
        meta = rig.get(owner, {})
        parent = meta.get("parent")
        groups.append(dict(name=owner, parent=parent if parent in rig else None,
                           pivot=pivots.get(owner, [0,0,0]),
                           axis=replay_vector(meta.get("axis", [0,1,0])).tolist(),
                           role=meta.get("role"), coupled=meta.get("coupled_to"),
                           ratio=meta.get("ratio", 1), start=offset, count=len(data)))
        meshes.append(data); offset += len(data)
    OUT.mkdir(parents=True, exist_ok=True)
    np.concatenate(meshes).tofile(OUT / "robot.bin")
    (OUT / "robot-rig.json").write_text(json.dumps(groups, separators=(",", ":")))
    print("Robot triangles", offset//3, "groups", len(groups))


if __name__ == "__main__":
    build()
