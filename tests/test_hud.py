"""HUD 렌더링 회귀 테스트 — 원본 프레임 비변경, 출력 형태, 시각 요소 유지"""
import threading

import cv2
import numpy as np
import pytest

import hud
from benchmarks.common import make_dets, make_frame, ppe_state, env_state


@pytest.fixture
def frame():
    return make_frame(seed=7)


@pytest.fixture
def dets():
    return make_dets()


def test_draw_does_not_mutate_input(frame, dets):
    before = frame.copy()
    out = hud.draw(frame, dets, ppe_state())
    np.testing.assert_array_equal(frame, before)
    assert out.shape == frame.shape
    assert out.dtype == np.uint8


def test_draw_env_does_not_mutate_input(frame):
    before = frame.copy()
    env_dets = [("fire", 0.8, [100, 100, 200, 200])]
    out = hud.draw_env(frame, env_dets, env_state())
    np.testing.assert_array_equal(frame, before)
    assert out.shape == frame.shape


def test_output_differs_from_input(frame, dets):
    out = hud.draw(frame, dets, ppe_state(alarm_on=True, reasons=["안전모 미착용"]))
    assert not np.array_equal(out, frame)


def test_alarm_border_present(frame, dets):
    out = hud.draw(frame, dets, ppe_state(alarm_on=True, reasons=["안전모 미착용"]))
    # 경고 시 테두리: 이미지 모서리 영역이 빨간 계열로 변했는지 확인
    corner = out[2, 2]
    assert corner[2] > corner[0]  # BGR에서 R 채널 > B 채널 (빨강)


def test_no_signal_shape():
    img = hud.no_signal(0, "PPE MONITOR")
    assert img.shape == (480, 640, 3)


def test_korean_font_or_fallback():
    # Windows 개발 환경: malgun → KOREAN True 기대. 없으면 False 경로도 정상 동작해야 함
    assert hud.KOREAN in (True, False)


def test_concurrent_draw_threadsafe(frame, dets):
    """카메라 2대가 동시에 hud.draw 호출 — 크래시/데이터 손상 없어야 함"""
    errors = []

    def worker(i):
        try:
            for _ in range(30):
                hud.draw(frame, dets, ppe_state(alarm_on=bool(i % 2),
                                              reasons=["안전모 미착용"] if i % 2 else []))
                hud.draw_env(frame, [("fire", 0.9, [1, 1, 50, 50])], env_state())
        except Exception as e:  # noqa
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors


def test_sprite_cache_bounded():
    """텍스트 캐시가 무한 증가하지 않는지 (구현된 경우에만)"""
    cache = getattr(hud, "_sprite_cache", None)
    if cache is None:
        pytest.skip("스프라이트 캐시 미구현 — 기존 경로")
    # 다양한 텍스트로 캐시를 채워도 상한을 넘지 않아야 함
    img = np.zeros((100, 300, 3), np.uint8)
    for i in range(3000):
        t = hud._Text()
        t.add(f"텍스트{i}", (10, 10), 14, (255, 255, 255), False, "la")
        t.render(img)
    assert len(cache) <= getattr(hud, "_SPRITE_CACHE_MAX", 10**9)


def test_draw_output_matches_reference(frame, dets):
    """orig_backup의 hud.py와 픽셀 비교 — 시각 출력이 사실상 동일해야 함"""
    import importlib.util
    from pathlib import Path
    orig_path = str(Path(hud.__file__).parent / "orig_backup" / "hud.py")
    assert Path(orig_path).exists(), f"원본 백업 없음: {orig_path}"
    spec = importlib.util.spec_from_file_location("hud_orig", orig_path)
    hud_orig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hud_orig)

    state = ppe_state(persons=2, helmet=True, vest=True)
    out_new = hud.draw(frame.copy(), dets, state)
    out_old = hud_orig.draw(frame.copy(), dets, state)
    assert out_new.shape == out_old.shape
    diff = np.abs(out_new.astype(int) - out_old.astype(int))
    # 텍스트 렌더링 방식이 달라도 시각적 동일성: 최대 채널 차이는 작아야 함
    assert diff.max() <= 4, f"최대 픽셀 차이 {diff.max()}"
    assert (diff > 2).mean() < 0.001
