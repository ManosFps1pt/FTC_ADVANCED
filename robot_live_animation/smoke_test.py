"""Automated smoke tests for the low-poly robot GLB, kinematics engine, CPU usage, and live server."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import socket
import struct
import time
import unittest
import urllib.request
from pathlib import Path

from robot_live_animation import LiveRobot, RobotKinematics

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
GLB_PATH = ASSETS_DIR / "robot.glb"
RIG_PATH = ASSETS_DIR / "robot_rig.json"


def _read_glb_json(path: Path) -> dict:
    data = path.read_bytes()
    magic, version, total_len = struct.unpack("<3I", data[:12])
    assert magic == 0x46546C67, "Invalid GLB header"
    assert version == 2, f"Unexpected GLB version {version}"
    assert total_len == len(data), "GLB length mismatch"
    c0_len, c0_type = struct.unpack("<2I", data[12:20])
    assert c0_type == 0x4E4F534A, "First GLB chunk must be JSON"
    return json.loads(data[20 : 20 + c0_len].decode("utf-8"))


class RobotLiveAnimationSmokeTests(unittest.TestCase):
    def test_01_glb_and_rig_integrity(self) -> None:
        self.assertTrue(GLB_PATH.is_file(), f"Missing {GLB_PATH}")
        self.assertTrue(RIG_PATH.is_file(), f"Missing {RIG_PATH}")
        self.assertLess(GLB_PATH.stat().st_size, 16 * 1024 * 1024, "Robot GLB exceeds 16 MB budget")

        rig = json.loads(RIG_PATH.read_text(encoding="utf-8"))
        self.assertLessEqual(rig["total_triangles"], 250_000, "Robot triangle budget exceeded 250k")
        self.assertEqual(len(rig["links"]), 31)

        gltf = _read_glb_json(GLB_PATH)
        node_names = {n.get("name") for n in gltf.get("nodes", [])}
        self.assertIn(rig["root_node"], node_names)
        self.assertIn("Chassis_Static", node_names)
        for link_name, meta in rig["links"].items():
            self.assertIn(meta["node"], node_names, f"Missing GLB node for {link_name}")

    def test_02_all_motion_links_and_coupling(self) -> None:
        kin = RobotKinematics()

        # 1. Turret yaw + clamping + coupled drive shaft & servo gears
        self.assertEqual(kin.turn_turret(250.0, immediate=True), 180.0)
        kin.turn_turret(45.0, immediate=True)
        self.assertAlmostEqual(kin.angles_deg["Turret_Pivot"], 45.0)
        self.assertAlmostEqual(kin.angles_deg["Turret_Drive_Shaft_Pivot"], -180.0)
        self.assertAlmostEqual(kin.angles_deg["Turret_Servo_Gear_L_Pivot"], 45.0)
        self.assertAlmostEqual(kin.angles_deg["Turret_Servo_Gear_R_Pivot"], 45.0)

        # 2. Hood tilt + clamping + coupled axle & servo gear
        self.assertEqual(kin.set_hood(-90.0, immediate=True), -25.0)
        self.assertEqual(kin.set_hood(45.0, immediate=True), 15.0)
        kin.set_hood(10.0, immediate=True)
        self.assertAlmostEqual(kin.angles_deg["Hood_Axle_Pivot"], -60.0)
        self.assertAlmostEqual(kin.angles_deg["Hood_Servo_Pivot"], 96.0)

        # 3. Shooter flywheel + coupled gears + counter rollers
        kin.spin_shooter(600.0, immediate=True)  # 600 RPM = 3600 deg/s
        kin.step(0.1)  # +360 deg on flywheel
        self.assertAlmostEqual(kin.angles_deg["Flywheel_Pivot"], 360.0, places=2)
        self.assertAlmostEqual(kin.angles_deg["Interm_Gear_Pivot"], -720.0, places=2)
        self.assertAlmostEqual(kin.angles_deg["Motor1_Shaft_Pivot"], 540.0, places=2)
        self.assertAlmostEqual(kin.angles_deg["Motor2_Shaft_Pivot"], 540.0, places=2)
        self.assertAlmostEqual(kin.angles_deg["Counter_Roller_Lower_Pivot"], -540.0, places=2)
        self.assertAlmostEqual(kin.angles_deg["Counter_Roller_Upper_Pivot"], -540.0, places=2)

        # 4. Intake motor + all 5 layers + lower axle
        kin.spin_intake(300.0, immediate=True)  # 1800 deg/s
        kin.step(0.1)  # +180 deg
        for layer in (
            "Intake_Motor_Pivot",
            "Intake_Layer1_Pivot",
            "Intake_Layer2_Pivot",
            "Intake_Layer3_Pivot",
            "Intake_Layer4_Pivot",
            "Intake_Layer5_Pivot",
            "Intake_5th_Lower_Axle_Pivot",
        ):
            self.assertAlmostEqual(kin.angles_deg[layer], 180.0, places=2)

        # 5. Flower arm & servo
        self.assertEqual(kin.set_flower(120.0, immediate=True), 80.0)
        kin.set_flower(50.0, immediate=True)
        self.assertAlmostEqual(kin.angles_deg["Flower_Servo_Pivot"], 80.0)

        # 6. Stopper gate (bool & degrees)
        kin.set_stopper(True, immediate=True)
        self.assertAlmostEqual(kin.angles_deg["Servo_Stop_Pivot"], 50.0)
        kin.set_stopper(False, immediate=True)
        self.assertAlmostEqual(kin.angles_deg["Servo_Stop_Pivot"], 0.0)

        # 7. Mecanum wheels + pulleys + drive mixing
        kin.drive(forward=1.0, strafe=0.0, turn=0.0, max_rpm=200.0, immediate=True)
        kin.step(0.1)
        for w, p in (
            ("Mecanum_FL", "DT_Pulley_FL"),
            ("Mecanum_FR", "DT_Pulley_FR"),
            ("Mecanum_BL", "DT_Pulley_BL"),
            ("Mecanum_BR", "DT_Pulley_BR"),
        ):
            self.assertAlmostEqual(kin.angles_deg[w], 120.0, places=2)
            self.assertAlmostEqual(kin.angles_deg[p], 120.0, places=2)

        # 8. Direct low-level override of EVERY single link + restore
        for link_name, meta in list(kin.links.items()):
            if meta.unit == "rpm":
                kin.set_link(link_name, 120.0, is_rpm=True, immediate=True)
                self.assertAlmostEqual(kin.rpms[link_name], 120.0, places=2)
                kin.set_link(link_name, 12.5, is_rpm=False, immediate=True)
                self.assertAlmostEqual(kin.angles_deg[link_name], 12.5, places=2)
            else:
                kin.set_link(link_name, 12.5, immediate=True)
                self.assertAlmostEqual(kin.angles_deg[link_name], 12.5, places=2)
        kin.clear_link_override()
        kin.reset(immediate=True)
        self.assertTrue(all(abs(v) < 1e-6 for v in kin.angles_deg.values()))

    def test_03_performance_and_low_cpu(self) -> None:
        kin = RobotKinematics()
        kin.turn_turret(90.0)
        kin.spin_shooter(3000.0)
        kin.spin_intake(500.0)
        kin.drive(0.8, 0.3, -0.2, move_chassis=True)

        t0 = time.perf_counter()
        for _ in range(6000):
            kin.step(1.0 / 60.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        per_step_us = (elapsed_ms * 1000.0) / 6000.0
        self.assertLess(per_step_us, 250.0, f"Kinematics step too slow: {per_step_us:.1f} us")

        # LiveRobot background thread CPU utilization check
        with LiveRobot(open_browser=False, tick_hz=30.0) as robot:
            robot.turn_turret(45.0)
            robot.spin_shooter(2500.0)
            cpu_start = time.process_time()
            wall_start = time.perf_counter()
            time.sleep(0.4)
            cpu_used = time.process_time() - cpu_start
            wall_used = time.perf_counter() - wall_start
            cpu_pct = (cpu_used / max(1e-6, wall_used)) * 100.0
            self.assertLess(cpu_pct, 10.0, f"Background CPU usage too high: {cpu_pct:.2f}%")

    def test_04_live_http_and_websocket_stream(self) -> None:
        with LiveRobot(open_browser=False, tick_hz=30.0) as robot:
            url = robot.url
            self.assertIsNotNone(url)
            assert url is not None

            # Verify HTTP endpoints
            with urllib.request.urlopen(url, timeout=3.0) as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
                self.assertIn("FTC 25070", html)

            with urllib.request.urlopen(url + "assets/robot_rig.json", timeout=3.0) as resp:
                self.assertEqual(resp.status, 200)
                rig = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(rig["root_node"], "Robot_Root")

            req = urllib.request.Request(
                url + "api/command",
                data=json.dumps({"cmd": "turn_turret", "args": {"angle": 33.0}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                self.assertEqual(resp.status, 200)
                res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(res["ok"])

            # Verify live WebSocket handshake & initial state frame
            host_port = url.replace("http://", "").rstrip("/")
            host, port_str = host_port.split(":")
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            with socket.create_connection((host, int(port_str)), timeout=3.0) as sock:
                handshake = (
                    f"GET /ws HTTP/1.1\r\n"
                    f"Host: {host_port}\r\n"
                    f"Upgrade: websocket\r\n"
                    f"Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    f"Sec-WebSocket-Version: 13\r\n\r\n"
                ).encode("ascii")
                sock.sendall(handshake)
                raw = sock.recv(4096)
                head_end = raw.find(b"\r\n\r\n")
                self.assertNotEqual(head_end, -1)
                head = raw[:head_end].decode("ascii")
                expected_accept = base64.b64encode(
                    hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                ).decode("ascii")
                self.assertIn("101 Switching Protocols", head)
                self.assertIn(expected_accept, head)

                # Read first WebSocket text frame
                buf = raw[head_end + 4 :]
                while len(buf) < 2:
                    buf += sock.recv(4096)
                b1, b2 = buf[0], buf[1]
                self.assertEqual(b1 & 0x0F, 1)
                length = b2 & 0x7F
                idx = 2
                if length == 126:
                    while len(buf) < 4:
                        buf += sock.recv(4096)
                    length = struct.unpack("!H", buf[2:4])[0]
                    idx = 4
                while len(buf) < idx + length:
                    buf += sock.recv(4096)
                msg = json.loads(buf[idx : idx + length].decode("utf-8"))
                self.assertEqual(msg["type"], "state")
                self.assertAlmostEqual(msg["data"]["targets"]["turret_deg"], 33.0)


    def test_05_field_lod_and_hive(self) -> None:
        field = _read_glb_json(ASSETS_DIR / "field_lod_v2.glb")
        triangles = sum(
            field["accessors"][p["indices"]]["count"] // 3
            if "indices" in p else field["accessors"][p["attributes"]["POSITION"]]["count"] // 3
            for mesh in field["meshes"] for p in mesh["primitives"]
        )
        self.assertLessEqual(triangles, 50_000)
        for side in ("Red", "Blue"):
            index = next(i for i, n in enumerate(field["nodes"]) if f"Hive_{side}_Pivot" in n.get("name", ""))
            rotation = field["nodes"][index].get("rotation", [0, 0, 0, 1])
            physical_angle = math.degrees(2 * math.atan2(rotation[0], rotation[3]))
            self.assertAlmostEqual(physical_angle, -30 if side == "Red" else 30, places=3)
            self.assertTrue(any(
                ch["target"]["path"] == "rotation" and ch["target"]["node"] == index
                for animation in field.get("animations", []) for ch in animation["channels"]
            ))
        self.assertTrue(any(
            m.get("name") == "Clear polycarbonate" and m.get("alphaMode") == "BLEND"
            for m in field["materials"]
        ))
        with LiveRobot(headless=True, open_browser=False) as robot:
            self.assertEqual(robot.get_state()["hive_red_deg"], 30.0)
            self.assertEqual(robot.get_state()["hive_blue_deg"], -30.0)
            self.assertEqual(robot.set_hive_tilt(99, "red"), 30.0)
            robot.set_hive_tilt(-12, "blue")
            self.assertEqual(robot.get_state()["hive_red_deg"], 30.0)
            self.assertEqual(robot.get_state()["hive_blue_deg"], -12.0)
            robot.animate_hive(True, "red")
            time.sleep(0.15)
            self.assertTrue(robot.get_state()["hive_animate"])
            self.assertNotEqual(robot.get_state()["hive_red_deg"], 30.0)
            self.assertEqual(robot.get_state()["hive_blue_deg"], -12.0)
            robot.stop_all()
            self.assertFalse(robot.get_state()["hive_animate"])
            robot.reset()
            self.assertEqual(robot.get_state()["hive_red_deg"], 30.0)
            self.assertEqual(robot.get_state()["hive_blue_deg"], -30.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
