"""CameraWorker / Failover 회귀 테스트 — 가상 카메라로 하드웨어 없이 검증"""
import threading
import time

import numpy as np
import pytest

import camera_worker as cw
from camera_worker import CameraWorker, Failover


class FakeCap:
    """가상 VideoCapture — read()가 프레임을 반환"""
    def __init__(self, opened=True, frame=None, fail_after=None):
        self._opened = opened
        self.frame = frame if frame is not None else np.zeros((480, 640, 3), np.uint8)
        self.fail_after = fail_after
        self.reads = 0
        self.released = False

    def isOpened(self):
        return self._opened

    def read(self):
        self.reads += 1
        if self.fail_after is not None and self.reads > self.fail_after:
            return False, None
        return True, self.frame

    def release(self):
        self.released = True
        self._opened = False


class FakeDetector:
    """detector(frame, fps) -> (view, [(alarm, event)]) 규약의 가짜 감지기"""
    title = "FAKE"
    def __init__(self, camera=0):
        self.camera = camera
        self.calls = 0
        self.alarm = type("A", (), {"on": False, "kind": "PPE", "reasons": [],
                                    "camera": camera, "reset": lambda s: None,
                                    "start": 0.0})()
        self.alarms = [self.alarm]
        self._run_lock = threading.Lock()

    def __call__(self, frame, fps):
        self.calls += 1
        return frame.copy(), []


@pytest.fixture
def fake_open(monkeypatch):
    caps = {}

    def opener(index):
        cap = FakeCap()
        caps[index] = cap
        return cap

    monkeypatch.setattr(cw, "open_camera", opener)
    return caps


def _worker(camera, detectors, q):
    return CameraWorker(camera, detectors, q)


def test_worker_runs_detector_and_sets_views(fake_open):
    import queue
    q = queue.Queue()
    d = FakeDetector(0)
    w = _worker(0, [d], q)
    w.start()
    try:
        deadline = time.time() + 3
        while d.calls < 3 and time.time() < deadline:
            time.sleep(0.02)
        assert d.calls >= 3
        views = w.get_views()
        assert views and views[0].shape == (480, 640, 3)
    finally:
        w.stop_flag.set()
        w.join(timeout=3)


def test_worker_stops_on_detector_error(fake_open):
    """감지기 예외 발생 시 해당 카메라 스레드가 ERROR 뷰와 함께 종료되는지"""
    import queue
    q = queue.Queue()

    class BadDetector(FakeDetector):
        def __call__(self, frame, fps):
            raise RuntimeError("boom")

    w = _worker(0, [BadDetector(0)], q)
    w.start()
    w.join(timeout=5)
    assert not w.is_alive()
    views = w.get_views()
    assert views  # NO SIGNAL (ERROR) 화면 설정됨


def test_no_signal_cached_or_created(fake_open):
    import queue
    w = _worker(1, [FakeDetector(1)], q := __import__("queue").Queue())
    ns1 = w._no_signal()
    ns2 = w._no_signal()
    assert len(ns1) == len(ns2) == 1
    assert ns1[0].shape == (480, 640, 3)


def test_detector_lock_shared(fake_open):
    d = FakeDetector(0)
    cw._detector_lock(d)
    assert hasattr(d, "_run_lock")
    assert cw._detector_lock(d) is d._run_lock


def test_adopt_give_back_cycle(fake_open):
    """Failover adopt → give_back 흐름이 워커 스레드에서 안전하게 반영되는지"""
    import queue
    q = queue.Queue()
    home = FakeDetector(0)
    guest_home = FakeDetector(1)
    guest_worker = _worker(1, [guest_home], q)   # 스레드 미시작, lend만 사용
    w = _worker(0, [home], q)
    w.start()
    guest_worker.lend(True)                     # 실제 Failover와 동일한 순서
    try:
        w.adopt(guest_worker.home)
        deadline = time.time() + 2
        while len(w.detectors) < 2 and time.time() < deadline:
            time.sleep(0.02)
        assert len(w.detectors) == 2
        assert guest_home.camera == 0   # 화면 CAM 번호가 실제 카메라로 변경

        done = []
        w.give_back(on_done=lambda: (done.append(1), guest_worker.lend(False)))
        deadline = time.time() + 2
        while (len(w.detectors) != 1 or not done) and time.time() < deadline:
            time.sleep(0.02)
        assert len(w.detectors) == 1
        assert done == [1]
        assert guest_home.camera == 1   # lend(False)가 원래 카메라 번호 복원
    finally:
        w.stop_flag.set()
        w.join(timeout=3)


def test_failover_tick_single_guest(fake_open):
    """카메라 1대 다운 → host가 guest 감지기 adopt, 복구 → give_back

    워커 스레드를 시작하지 않고 _apply_ops/_apply_switch를 직접 호출해
    상태기계만 검증한다 (스레드 생명주기는 다른 테스트에서 검증).
    """
    import queue
    import unittest.mock as mock
    q = queue.Queue()
    a_home, b_home = FakeDetector(0), FakeDetector(1)
    wa = _worker(0, [a_home], q)
    wb = _worker(1, [b_home], q)
    wa.connected, wb.connected = True, False

    fo = Failover([wa, wb])
    with mock.patch.object(CameraWorker, "is_alive", lambda self: True):
        assert fo.tick() is True          # adopt 요청 큐잉
        wa._apply_ops()                   # 워커 스레드 대신 수동 반영
        assert fo.host is wa
        assert len(wa.detectors) == 2
        assert b_home.camera == 0         # 화면 CAM 번호가 실제 카메라로

        wb.connected = True               # guest 카메라 복구
        assert fo.tick() is True          # give_back 요청 큐잉
        wa._apply_ops()                   # give_back + on_done(lend 해제) 반영
        assert fo.host is None
        assert len(wa.detectors) == 1
        assert b_home.camera == 1         # 원래 카메라 번호로 복원
        assert wb.lent is False
