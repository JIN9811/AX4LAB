import pytest
from rebot_vr_mock.held_route import check_contacts,check_recovery


def test_bounded_home_contact_only():
    pair=('left_link2','left_link5')
    check_contacts({pair:.0004},{pair:.0003})
    for contacts in [{pair:.00041},{('table_top','specimen'):1e-9},{('left_link1','left_link3'):.0001}]:
        with pytest.raises(RuntimeError):check_contacts({pair:.0004},contacts)
    with pytest.raises(RuntimeError):check_contacts({pair:.003001},{})


def test_recovery_can_only_move_inward_until_official_bounds():
    limits={'right_joint2':(0.,2.)}
    check_recovery({'right_joint2':-.01},{'right_joint2':-.005},limits)
    with pytest.raises(RuntimeError):check_recovery({'right_joint2':-.01},{'right_joint2':-.02},limits)
    with pytest.raises(RuntimeError):check_recovery({'right_joint2':.01},{'right_joint2':-.005},limits)


@pytest.mark.parametrize('depth',[.0008546227443733748,.003])
@pytest.mark.parametrize('side',['left','right'])
def test_known_home_gap_up_to_three_mm_still_rejects_deepening(depth,side):
    pair=(side+'_link2',side+'_link5')
    check_contacts({pair:depth},{pair:depth})
    check_contacts({pair:depth},{pair:depth/2})
    with pytest.raises(RuntimeError):check_contacts({pair:depth},{pair:depth+1e-6})
    with pytest.raises(RuntimeError):check_contacts({}, {pair:depth})
