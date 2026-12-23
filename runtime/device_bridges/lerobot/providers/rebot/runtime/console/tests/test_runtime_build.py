import os
from pathlib import Path
from rebot_tasks.runtime_build import source_build_id, build_error


def test_changed_content_is_detected_even_with_older_identical_timestamp(tmp_path):
    (tmp_path/'src').mkdir();(tmp_path/'include').mkdir()
    (tmp_path/'CMakeLists.txt').write_text('project(test)')
    source=tmp_path/'src/motion.cpp';source.write_text('old code')
    os.utime(source,(100,100));old=source_build_id(tmp_path)
    source.write_text('new code');os.utime(source,(100,100))
    current=source_build_id(tmp_path)
    assert old != current
    assert 'mismatch' in build_error({'runtime_build_id':old},current)
    assert build_error({'runtime_build_id':current},current)==''
    os.utime(source,(1,1))
    assert source_build_id(tmp_path)==current


def test_legacy_runtime_is_not_reported_compatible():
    assert 'missing' in build_error({},'a'*64)
    assert build_error({'runtime_build_id':'a'*64},'a'*64)==''
