"""카카오 알림 로직 테스트 — 네트워크는 모두 Mock"""
import json
import threading
import time

import pytest

import kakao_notify as kn


@pytest.fixture
def kakao_sandbox(tmp_path, monkeypatch):
    """설정/토큰 파일을 tmp로, 네트워크 함수를 Mock으로 교체"""
    cfg = dict(kn.DEFAULT_CONFIG)
    cfg["rest_api_key"] = "test_key"
    cfg["friend_uuids"] = ["u1"]
    cfg_file = tmp_path / "kakao_config.json"
    cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
    tok_file = tmp_path / "kakao_token.json"
    tok_file.write_text(json.dumps({"access_token": "tok", "expires_at": time.time() + 3600}),
                        encoding="utf-8")
    monkeypatch.setattr(kn, "CONFIG_FILE", cfg_file)
    monkeypatch.setattr(kn, "TOKEN_FILE", tok_file)
    kn._last_sent.clear()
    return cfg


def _mock_network(monkeypatch, me_ok=True, friends_ok=True, upload_ok=True):
    calls = {"me": 0, "friends": 0, "upload": 0}

    def fake_me(text, image=None):
        calls["me"] += 1
        if not me_ok:
            raise RuntimeError("me fail")
        return {}

    def fake_friends(text, uuids=None, image=None):
        calls["friends"] += 1
        if not friends_ok:
            raise RuntimeError("friends fail")
        return {"successful_receiver_uuids": ["u1"]}

    def fake_upload(cfg, path):
        calls["upload"] += 1
        if not upload_ok:
            raise RuntimeError("upload fail")
        return {"url": "http://img", "width": 640, "height": 480}

    monkeypatch.setattr(kn, "send_to_me", fake_me)
    monkeypatch.setattr(kn, "send_to_friends", fake_friends)
    monkeypatch.setattr(kn, "upload_image", fake_upload)
    return calls


def test_cooldown_blocks_second_send(kakao_sandbox, monkeypatch):
    calls = _mock_network(monkeypatch)
    assert kn.send_alert("msg1", "ppe-x") is True
    assert kn.send_alert("msg2", "ppe-x") is False   # 60초 쿨다운
    assert kn.send_alert("msg3", "fire-x") is True   # 다른 kind는 허용
    assert calls["me"] == 2


def test_failed_send_does_not_consume_cooldown(kakao_sandbox, monkeypatch):
    calls = _mock_network(monkeypatch, me_ok=False, friends_ok=False)
    assert kn.send_alert("msg1", "ppe-x") is False
    # 실패 후 쿨다운이 소비되지 않아 즉시 재시도 가능해야 함
    calls2 = _mock_network(monkeypatch, me_ok=True, friends_ok=True)
    assert kn.send_alert("msg2", "ppe-x") is True


def test_partial_success_counts_as_delivered(kakao_sandbox, monkeypatch):
    _mock_network(monkeypatch, me_ok=True, friends_ok=False)
    # 나에게는 성공 → 쿨다운 소비(재시도 폭풍 방지), 결과는 True
    assert kn.send_alert("msg", "ppe-x") is True
    assert kn.send_alert("msg2", "ppe-x") is False


def test_friends_failure_does_not_skip_me(kakao_sandbox, monkeypatch):
    """send_to_me 실패 시 send_to_friends가 호출되지 않던 구조 개선 검증"""
    calls = _mock_network(monkeypatch, me_ok=False, friends_ok=True)
    kn.send_alert("msg", "ppe-x")
    assert calls["friends"] == 1   # 친구 채널도 독립적으로 시도


def test_no_friends_configured(kakao_sandbox, monkeypatch):
    cfg = json.loads(kn.CONFIG_FILE.read_text(encoding="utf-8"))
    cfg["friend_uuids"] = []
    kn.CONFIG_FILE.write_text(json.dumps(cfg), encoding="utf-8")
    _mock_network(monkeypatch)
    # send_to_friends가 None 반환해도 me 성공이면 True
    monkeypatch.setattr(kn, "send_to_friends",
                        lambda *a, **k: None)
    assert kn.send_alert("msg", "ppe-x") is True


def test_config_cached_but_reload_on_change(kakao_sandbox, monkeypatch):
    """설정 캐시가 파일 변경을 반영하는지"""
    _mock_network(monkeypatch)
    kn.send_alert("m1", "k1")
    cfg = json.loads(kn.CONFIG_FILE.read_text(encoding="utf-8"))
    cfg["link_url"] = "https://changed.example"
    kn.CONFIG_FILE.write_text(json.dumps(cfg), encoding="utf-8")
    # mtime/size 변화 → 다음 호출에서 새 값 로드되어야 함
    kn.send_alert("m2", "k2")
    # load_config를 직접 호출해 검증
    loaded = kn.load_config()
    assert loaded["link_url"] == "https://changed.example"


def test_concurrent_same_kind_no_duplicate(kakao_sandbox, monkeypatch):
    """동시 호출 시 같은 kind 중복 전송 방지"""
    calls = _mock_network(monkeypatch)
    barrier = threading.Barrier(2)
    results = []

    def worker():
        barrier.wait()
        results.append(kn.send_alert("same", "ppe-race"))

    ts = [threading.Thread(target=worker) for _ in range(2)]
    for t in ts: t.start()
    for t in ts: t.join()
    # 정확히 1건만 실제 전송되어야 함 (나+친구 채널 합산 calls['me']==1)
    assert calls["me"] == 1
    assert sorted(results) == [False, True]
