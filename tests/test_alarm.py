"""Alarm 디바운스 상태기계 테스트"""
import time

from alarm import Alarm


def test_on_after_on_frames():
    a = Alarm("PPE", 5, 15)
    events = [a.update(True, ["x"]) for _ in range(4)]
    assert all(e is None for e in events)
    assert a.update(True, ["x"]) == "ON"
    assert a.on


def test_off_after_off_frames():
    a = Alarm("PPE", 3, 4)
    for _ in range(2):
        a.update(True, [])
    assert a.update(True, []) == "ON"   # 3번째 연속 위반에서 ON
    # 정상 3프레임 -> 아직 OFF 아님
    assert all(a.update(False, []) is None for _ in range(3))
    assert a.update(False, []) == "OFF"
    assert not a.on


def test_bad_counter_resets_on_good():
    a = Alarm("PPE", 3, 5)
    a.update(True, []); a.update(True, [])
    a.update(False, [])          # good=1, bad=0
    assert a.update(True, []) is None
    assert a.update(True, []) is None
    assert a.update(True, []) == "ON"   # 다시 3연속


def test_snap_interval():
    a = Alarm("PPE", 1, 100)
    assert a.update(True, []) == "ON"   # on_frames=1 → 첫 위반에서 ON
    # last_snap = ON 시각. SNAPSHOT_INTERVAL(10s) 전에는 SNAP 없음
    a.last_snap = time.time() - 11   # 11초 전으로 조작
    assert a.update(True, []) == "SNAP"


def test_reset_returns_off_when_on():
    a = Alarm("FIRE", 1, 10)
    a.update(True, [])
    assert a.on
    assert a.reset() == "OFF"
    assert not a.on


def test_reset_when_off_returns_none():
    a = Alarm("FIRE", 5, 10)
    assert a.reset() is None


def test_progress():
    a = Alarm("PPE", 5, 15)
    assert a.progress == 0
    a.update(True, [])
    a.update(True, [])
    assert abs(a.progress - 0.4) < 1e-9
    for _ in range(3):
        a.update(True, [])
    assert a.on and a.progress == 0  # ON 이후 progress=0


def test_reasons_updated_only_on_violation():
    a = Alarm("PPE", 2, 2)
    a.update(True, ["안전모 미착용"])
    a.update(False, ["다른 이유"])
    assert a.reasons == ["안전모 미착용"]  # 정상 프레임은 reasons 유지
