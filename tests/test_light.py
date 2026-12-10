"""조도(LightMeter) 계산 회귀 테스트 — 밝기 값 및 판정 동일성"""
import cv2
import numpy as np

from detectors.light import LightMeter
from config import DARK_LEVEL


def frame_solid(v):
    return np.full((480, 640, 3), v, np.uint8)


def test_uniform_frame_brightness():
    m = LightMeter()
    dark, reasons = m.check(frame_solid(100))
    # 균일 프레임: resize 후에도 100, gray=100, 평균=100 → EMA 첫값=100
    assert abs(m.brightness - 100.0) < 1e-6
    assert not dark


def test_dark_frame_detected():
    m = LightMeter()
    for _ in range(5):
        dark, reasons = m.check(frame_solid(30))
    assert dark
    assert reasons == ["조도 부족"]
    assert m.brightness < DARK_LEVEL


def test_near_threshold_both_sides():
    # 임계값 바로 위/아래 프레임이 올바르게 판정되는지 (경계 정확 일치는 fp 특성상 배제)
    for value, expect_dark in ((DARK_LEVEL + 5, False), (DARK_LEVEL - 5, True)):
        m = LightMeter()
        for _ in range(40):          # EMA 수렴
            dark, _ = m.check(frame_solid(value))
        assert dark == expect_dark, f"value={value} brightness={m.brightness}"


def test_ema_smoothing():
    m = LightMeter()
    m.check(frame_solid(200))
    first = m.brightness
    m.check(frame_solid(0))
    # 두 번째 값은 0.8*이전 + 0.2*0 — 이전과 새 값 사이
    assert 0 < m.brightness < first
    assert abs(m.brightness - (0.8 * first)) < 1e-6


def test_matches_reference_computation():
    """참조 구현(resize→gray→np.mean)과 동일한 값인지 검증"""
    rng = np.random.default_rng(0)
    frame = rng.integers(0, 255, (480, 640, 3), dtype=np.uint8)
    m = LightMeter()
    m.check(frame)
    gray = cv2.cvtColor(cv2.resize(frame, (160, 120)), cv2.COLOR_BGR2GRAY)
    expected = float(np.mean(gray))
    assert abs(m.brightness - expected) < 1e-6


def test_gray_conversion_equivalence():
    """BGR→GRAY 후 평균 = 채널별 가중합 평균 (OpenCV 가중치)"""
    frame = np.zeros((100, 100, 3), np.uint8)
    frame[:, :, 0] = 255  # B만
    m = LightMeter()
    m.check(cv2.resize(frame, (640, 480), interpolation=cv2.INTER_NEAREST))
    # gray(B=255) = 0.114*255 ≈ 29.07
    assert 28 < m.brightness < 30
