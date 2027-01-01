import math
import unittest
from local_renderer.field_scene import interpolate_pose, camera_settings


class FieldSceneTests(unittest.TestCase):
    def setUp(self):
        self.samples = [
            {"values": {"p": {"x": 0, "y": 2, "headingRad": math.radians(170)}}},
            {"values": {"p": {"x": 10, "y": 6, "headingRad": math.radians(-170)}}},
        ]

    def test_interpolates_shortest_heading(self):
        p = interpolate_pose([0, .1], self.samples, "p", .05)
        self.assertAlmostEqual(p[0], 5)
        self.assertAlmostEqual(p[1], 4)
        self.assertAlmostEqual(abs(p[2]), math.pi)

    def test_does_not_bridge_long_gaps(self):
        self.assertIsNone(interpolate_pose([0, 2], self.samples, "p", 1))
        self.assertIsNone(interpolate_pose([0, .1], self.samples, "p", -.1))

    def test_missing_pose(self):
        self.samples[1]["values"]["p"] = None
        self.assertIsNone(interpolate_pose([0, .1], self.samples, "p", .5))
        self.assertIsNotNone(interpolate_pose([0, .1], self.samples, "p", .05))

    def test_camera_defaults(self):
        self.assertEqual(camera_settings()["zoom"], 1)


if __name__ == "__main__":
    unittest.main()
