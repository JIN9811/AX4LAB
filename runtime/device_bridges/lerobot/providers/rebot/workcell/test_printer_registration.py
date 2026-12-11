import unittest
from pathlib import Path
import numpy as np

from printer_registration import register_printer, front_heading


class PrinterRegistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).parent
        cls.frame = dict(np.load(root/'tests/data/printer-partial-base.npz'))
        cls.reference = dict(np.load(root/'registration/printer.npz'))

    def fit(self, base=None, body=None, seed=None):
        f, r = self.frame, self.reference
        return register_printer(f['base'] if base is None else base,
                                f['body'] if body is None else body,
                                r['points'], r['normals'],
                                f['seed'] if seed is None else seed)

    def test_missing_rectangular_corner_does_not_discard_visible_body(self):
        from corner_registration import register_box_corner
        f = self.frame
        with self.assertRaises(ValueError):
            register_box_corner(f['base'], f['seed'], int(f['side']), end_sign=int(f['end']))
        result = self.fit()
        self.assertTrue(result['accepted'], result)
        self.assertGreater(result['fitness'], .8)
        self.assertLess(result['rmse_mm'], 8)  # Existing surface-fit acceptance.
        # RGB shows an almost table-parallel front. Unconstrained upper-body
        # ICP previously turned this same frame by about 17 degrees.
        self.assertLess(abs(np.rad2deg(result['xy_yaw'][2]-f['seed'][2])), 3)
        self.assertIn(result['ensemble']['selected'], ('base_surface_icp', 'body_surface_icp', 'surface_consensus'))
        self.assertGreaterEqual(len(result['ensemble']['candidates']), 2)

    def test_actual_cloud_motion_is_recovered_instead_of_returning_saved_pose(self):
        f = self.frame
        expected = np.array(self.fit()['xy_yaw'])
        angle = .04
        c, s = np.cos(angle), np.sin(angle)
        rotation = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
        translation = np.array([.025, -.015, 0.])
        moved = self.fit(f['base']@rotation.T+translation,
                         f['body']@rotation.T+translation)
        self.assertTrue(moved['accepted'], moved)
        wanted_xy = rotation[:2, :2]@expected[:2]+translation[:2]
        np.testing.assert_allclose(moved['xy_yaw'][:2], wanted_xy, atol=.003)
        self.assertLess(abs(moved['xy_yaw'][2]-expected[2]-angle), np.deg2rad(3))

    def test_no_base_evidence_does_not_accept_an_internal_surface_match(self):
        with self.assertRaises(ValueError):
            self.fit(base=np.empty((0, 3)))


if __name__ == '__main__':
    unittest.main()


def test_front_pitch_is_not_misread_as_yaw():
    rng=np.random.default_rng(39)
    x=rng.uniform(-.13,.13,1500)
    z=.020+.035*x+rng.normal(0,.002,len(x))
    # Sloped front with height correlated to visible X: XY PCA has false yaw.
    y=-.203+.8*z+rng.normal(0,.0003,len(x))
    local=np.c_[x,y,z]
    yaw=np.deg2rad(12);c,s=np.cos(yaw),np.sin(yaw)
    rotation=np.array([[c,-s,0],[s,c,0],[0,0,1]])
    points=local@rotation.T+[.8,-.3,0]
    result=front_heading(points,np.array([.8,-.3,yaw]))
    assert abs(np.rad2deg(result)-12)<.1


def test_recorded_front_rotation_does_not_drift_with_previous_layout_seed():
    root=Path(__file__).parent
    f=dict(np.load(root/'tests/data/printer-front-skirt.npz'))
    ref=dict(np.load(root/'registration/printer.npz'))
    headings=[]
    for delta in [-3,0,3,5]:
        seed=f['seed'].copy();seed[2]=np.deg2rad(-90+delta)
        result=register_printer(f['base'],f['body'],ref['points'],ref['normals'],seed,corner=f['corner'])
        assert result['accepted'],result
        heading=np.rad2deg(result['xy_yaw'][2])+90;headings.append(heading)
        assert abs(heading)<.3
        assert result['ensemble']['heading_method']=='robust_3d_front_plane'
    assert np.ptp(headings)<.3
