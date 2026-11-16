def test_verifier_generates_real_geometry_without_slicer_or_devices(tmp_path):
    from scripts.verify_airless_tire_designer import verify
    report = verify(tmp_path, families=['straight'])
    assert report['hardware_actions'] is False
    assert report['physical_validation'] is False
    row = report['families'][0]
    assert row['geometry_valid'] and 'slice' not in row
    assert (tmp_path/'straight/geometry/geometry.stl').is_file()
    assert (tmp_path/'verification.json').is_file()
