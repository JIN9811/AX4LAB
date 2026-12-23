import math
import json
from pathlib import Path
import unittest
import cv2
import numpy as np


def scene(angle=0., camera_angle=0., pan=(.5, 0.)):
    intr = dict(fx=780., fy=780., ppx=448., ppy=252., coeffs=[0., 0., 0., 0., 0.])
    c, s = np.cos(camera_angle), np.sin(camera_angle)
    t = np.eye(4)
    t[:3, :3] = np.array([[c, s, 0], [s, -c, 0], [0, 0, -1]])
    t[:3, 3] = [.5, 0., 1.0]
    camera = dict(world_from_color=t.tolist(), support_plane_world=dict(normal=[0., 0., 1.], d=0.))
    direction = np.array([np.cos(angle), np.sin(angle)])
    tangent = np.array([-direction[1], direction[0]])
    rgb = np.full((504, 896, 3), 225, np.uint8)
    mask = np.zeros(rgb.shape[:2], np.uint8)
    k = np.array([[intr['fx'], 0, intr['ppx']], [0, intr['fy'], intr['ppy']], [0, 0, 1]])

    def pixels(coords):
        xy = np.array(pan) + np.array(coords) @ np.array([direction, tangent])
        world = np.c_[xy, np.full(len(xy), .045)]
        cam = (world - t[:3, 3]) @ t[:3, :3]
        p, _ = cv2.projectPoints(cam, np.zeros(3), np.zeros(3), k, np.zeros(5))
        return p[:, 0].round().astype(np.int32)

    hull = pixels([[-.17, -.095], [.095, -.095], [.095, .095], [-.17, .095]])
    cv2.fillConvexPoly(rgb, hull, (175, 177, 180)); cv2.fillConvexPoly(mask, hull, 1)
    # Straight LCD frame + body fascia lines; irregular patches must not set yaw.
    for a, b, color in [(-.15, -.145, (65, 65, 65)), (-.138, -.11, (25, 28, 30)), (-.102, -.097, (55, 55, 55))]:
        cv2.fillConvexPoly(rgb, pixels([[a, -.07], [b, -.07], [b, .07], [a, .07]]), color)
    cv2.fillConvexPoly(rgb, pixels([[-.14, -.065], [-.106, -.065], [-.114, -.045], [-.14, -.045]]), (15, 100, 215))
    cv2.fillConvexPoly(rgb, pixels([[-.13, .045], [-.111, .045], [-.111, .065], [-.13, .065]]), (15, 100, 215))
    # A misleading adjacent edge outside the scale should be excluded by mask/ROI.
    cv2.line(rgb, (600, 40), (650, 460), (0, 0, 0), 3)
    return rgb, intr, camera, np.array(pan), direction, mask


class ScaleHeadingTests(unittest.TestCase):
    def test_recorded_irregular_blue_patches_follow_straight_lcd_edges(self):
        from scale_heading import estimate_heading
        with np.load(Path(__file__).parent / 'tests/data/scale-heading-fascia.npz') as f:
            direction, details = estimate_heading(f['rgb'], json.loads(str(f['intrinsics_json'])),
                json.loads(str(f['camera_json'])), f['pan_xy'], f['coarse_direction'], f['body_mask'])
            coarse = math.degrees(math.atan2(f['coarse_direction'][1], f['coarse_direction'][0]))
        observed = math.degrees(math.atan2(direction[1], direction[0]))
        self.assertGreater(observed, 177.)
        self.assertLess(observed, 180.)
        self.assertGreater(observed - coarse, 2.5)
        self.assertEqual(details['method'], 'rgb_parallel_fascia_edges')

    def test_rotated_object_camera_and_translation(self):
        from scale_heading import estimate_heading
        for angle, camera_angle, pan in [(0., 0., (.5, 0.)), (.7, -.4, (.55, -.02)), (2.8, .6, (.48, .035)), (-1.8, .25, (.53, -.025))]:
            with self.subTest(angle=angle, camera=camera_angle):
                rgb, intr, camera, pan, expected, mask = scene(angle, camera_angle, pan)
                biased = np.array([np.cos(angle + .11), np.sin(angle + .11)])
                actual, details = estimate_heading(rgb, intr, camera, pan, biased, mask)
                self.assertGreater(float(actual @ expected), math.cos(math.radians(1.7)), details)
                self.assertGreaterEqual(details['selected_edge_count'], 3)

    def test_empty_image_is_not_an_observed_heading(self):
        from scale_heading import estimate_heading
        rgb, intr, camera, pan, direction, mask = scene()
        with self.assertRaisesRegex(ValueError, '직선'):
            estimate_heading(np.full_like(rgb, 160), intr, camera, pan, direction, mask)

    def test_mask_excludes_all_edges(self):
        from scale_heading import estimate_heading
        rgb, intr, camera, pan, direction, mask = scene()
        with self.assertRaisesRegex(ValueError, '직선'):
            estimate_heading(rgb, intr, camera, pan, direction, np.zeros_like(mask))


if __name__ == '__main__':
    unittest.main()
