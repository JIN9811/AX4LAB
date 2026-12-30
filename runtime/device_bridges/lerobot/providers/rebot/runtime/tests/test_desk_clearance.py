"""Regression coverage for the robot-facing desk collision margin."""
import numpy as np

from rebot_vr_mock.desk_clearance import desk_front_vertices


def test_desk_moves_front_rim_only_even_when_frame_is_in_the_same_mesh():
    rim = np.array([[x, y, z] for z in (.730, .748) for y in (-.300, .300) for x in (-.8, .8)])
    frame = np.array([[0, -.290, z] for z in (.010, .727, .730)])
    vertices = np.vstack((rim, frame))
    faces = np.array([[0, 1, 4], [1, 5, 4], [2, 3, 6], [3, 7, 6], [8, 9, 10]])
    result = desk_front_vertices('desk', vertices, faces)
    expected = vertices.copy()
    expected[[0, 1, 4, 5], 1] = -.310
    np.testing.assert_allclose(result, expected)
    assert vertices[0, 1] == -.300
    assert desk_front_vertices('desk', result, faces) is result
    assert desk_front_vertices('printer', vertices, faces) is vertices


def test_apron_adds_ten_mm_on_one_side_of_existing_collision_slab():
    slab = np.array([[x, y, z] for x in (-.005, .005) for y in (-.45, .45) for z in (-.089, .089)])
    faces = np.array([[0, 1, 2]])
    result = desk_front_vertices('foamboard', slab, faces)
    np.testing.assert_allclose(result[:4, 0], -.015)
    np.testing.assert_array_equal(result[4:], slab[4:])
    np.testing.assert_array_equal(result[:, 1:], slab[:, 1:])
    assert desk_front_vertices('foamboard', result, faces) is result
