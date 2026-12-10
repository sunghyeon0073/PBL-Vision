"""화면 합성(side_by_side) 및 후처리 배치 변환 테스트"""
import cv2
import numpy as np
import pytest

import safety_alarm
from benchmarks.common import make_frame


def test_side_by_side_two_views():
    v1 = np.zeros((480, 640, 3), np.uint8)
    v2 = np.zeros((240, 320, 3), np.uint8)   # 다른 해상도 → 480 높이로 리사이즈
    out = safety_alarm.side_by_side([v1, v2])
    assert out.shape[0] == 480
    assert out.shape[1] == 640 + 640   # v2도 480 높이 → 너비 640


def test_side_by_side_same_height_no_resize_needed():
    v1 = np.full((480, 640, 3), 100, np.uint8)
    v2 = np.full((480, 640, 3), 200, np.uint8)
    out = safety_alarm.side_by_side([v1, v2])
    assert out.shape == (480, 1280, 3)
    np.testing.assert_array_equal(out[:, :640], v1)
    np.testing.assert_array_equal(out[:, 640:], v2)


def test_side_by_side_single():
    v = np.zeros((480, 640, 3), np.uint8)
    out = safety_alarm.side_by_side([v])
    assert out.shape == (480, 640, 3)


def test_side_by_side_does_not_mutate_inputs():
    v1 = make_frame(seed=1)
    v2 = make_frame(seed=2)
    a, b = v1.copy(), v2.copy()
    safety_alarm.side_by_side([v1, v2])
    np.testing.assert_array_equal(v1, a)
    np.testing.assert_array_equal(v2, b)
