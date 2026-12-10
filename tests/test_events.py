"""이벤트 처리/스냅샷/CSV/카카오 알림 테스트 — tmp 디렉터리 사용, 네트워크 없음"""
import csv
import threading
import time
from pathlib import Path

import numpy as np
import pytest

import events
import ledger
import ledger_hook
from alarm import Alarm
from benchmarks.common import make_frame


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """이벤트 저장소를 tmp로 격리하고 recorder/알림을 안전하게 초기화"""
    monkeypatch.setattr(events, "LOG_DIR", tmp_path)
    # record_event의 db_path 기본값은 def 시점에 바인딩되므로 DEFAULT_DB 교체로는
    # 우회되지 않는다 → db_path를 강제하는 partial로 교체
    import functools
    monkeypatch.setattr(
        ledger, "record_event",
        functools.partial(ledger.record_event, db_path=tmp_path / "ledger.db"))
    monkeypatch.setattr(ledger_hook, "ledger", ledger)
    monkeypatch.setattr(events, "kakao_notify", None)   # 알림 비활성
    f, writer = events.open_log()
    if hasattr(events, "start_recorder"):
        events.start_recorder(writer, f)
    yield tmp_path, f, writer
    if hasattr(events, "shutdown"):
        events.shutdown()
    # ledger_hook의 단일 워커는 비동기 — monkeypatch 해제 전에 tmp DB 기록이
    # 모두 끝날 때까지 기다려야 실제 ledger.db를 오염시키지 않는다
    _wait_ledger(tmp_path / "ledger.db")
    f.close()


def _wait_ledger(db_path, timeout=3.0):
    deadline = time.time() + timeout
    last, stable = -1, 0
    while time.time() < deadline:
        try:
            n = len(ledger.read_blocks(db_path))
        except Exception:
            n = 0
        if n == last:
            stable += 1
            if stable >= 3:
                return
        else:
            stable, last = 0, n
        time.sleep(0.05)


def _alarm(kind="PPE", on=True):
    a = Alarm(kind, 5, 15)
    a.on = on
    a.start = time.time() - 2
    a.reasons = ["안전모 미착용"]
    a.events = 1
    return a


def _view():
    return make_frame(seed=3)


def _drain(events_q_timeout=0.05):
    time.sleep(events_q_timeout)


def test_on_event_writes_snapshot_and_csv(sandbox):
    tmp, f, writer = sandbox
    events.handle_event(_alarm(), "ON", _view(), writer, f)
    _drain(0.3)
    jpgs = list(tmp.glob("*.jpg"))
    assert len(jpgs) == 1
    with open(tmp / "log.csv", encoding="utf-8-sig") as fp:
        rows = list(csv.reader(fp))
    assert rows[0] == ["시간", "종류", "상태", "이유", "사진"]
    on_rows = [r for r in rows[1:] if r[2] == "ON"]
    assert len(on_rows) == 1 and on_rows[0][1] == "PPE"
    assert on_rows[0][4] == jpgs[0].name


def test_event_order_preserved(sandbox):
    tmp, f, writer = sandbox
    a = _alarm()
    events.handle_event(a, "ON", _view(), writer, f)
    events.handle_event(a, "SNAP", _view(), writer, f)
    events.handle_event(a, "SNAP", _view(), writer, f)
    events.handle_event(a, "OFF", _view(), writer, f)
    _drain(0.5)
    with open(tmp / "log.csv", encoding="utf-8-sig") as fp:
        states = [r[2] for r in list(csv.reader(fp))[1:]]
    assert states == ["ON", "ON", "ON", "OFF"]  # SNAP도 ON 상태로 기록됨(상태열은 ON)
    assert len(list(tmp.glob("*.jpg"))) == 3    # ON + SNAP 2


def test_off_event_no_snapshot(sandbox):
    tmp, f, writer = sandbox
    events.handle_event(_alarm(), "OFF", _view(), writer, f)
    _drain(0.3)
    assert not list(tmp.glob("*.jpg"))
    with open(tmp / "log.csv", encoding="utf-8-sig") as fp:
        rows = list(csv.reader(fp))
    assert rows[1][2] == "OFF" and "지속" in rows[1][3]


def test_shutdown_drains_pending(sandbox):
    tmp, f, writer = sandbox
    for _ in range(5):
        events.handle_event(_alarm(), "SNAP", _view(), writer, f)
    # shutdown이 대기 중인 이벤트를 처리해야 함
    if hasattr(events, "shutdown"):
        events.shutdown()
    else:
        _drain(0.5)
    with open(tmp / "log.csv", encoding="utf-8-sig") as fp:
        n = len(list(csv.reader(fp))) - 1
    assert n == 5


def test_ledger_recorded_for_events(sandbox):
    tmp, f, writer = sandbox
    events.handle_event(_alarm(), "ON", _view(), writer, f)
    # ledger_hook은 백그라운드 단일 워커 — 기록이 나타날 때까지 폴링
    deadline = time.time() + 3
    blocks = []
    while time.time() < deadline:
        try:
            blocks = ledger.read_blocks(tmp / "ledger.db")
        except Exception:
            blocks = []
        if any(b["event"] == "ALARM_ON" for b in blocks):
            break
        time.sleep(0.05)
    kinds = [b["event"] for b in blocks]
    assert "ALARM_ON" in kinds


def test_kakao_notify_failure_does_not_break(sandbox, monkeypatch):
    tmp, f, writer = sandbox

    class FakeKakao:
        @staticmethod
        def send_alert(*a, **k):
            raise RuntimeError("network down")

    monkeypatch.setattr(events, "kakao_notify", FakeKakao)
    events.handle_event(_alarm(), "ON", _view(), writer, f)
    _drain(0.4)
    assert list(tmp.glob("*.jpg"))   # 알림 실패와 무관하게 사진은 저장됨


def test_save_snapshot_filename_unique(sandbox):
    tmp, f, writer = sandbox
    a = _alarm()
    p1 = events.save_snapshot(_view(), a, writer, f)
    p2 = events.save_snapshot(_view(), a, writer, f)
    assert p1[1] is not None and p2[1] is not None
    assert p1[1].name != p2[1].name
