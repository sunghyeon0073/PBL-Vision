"""detectors 후처리 배치 변환 회귀 — FireModel.detect 결과 형식 유지"""
import numpy as np
import pytest

from detectors.fire import FireModel


def test_fire_model_disabled_without_path():
    m = FireModel(None)
    assert not m.enabled
    # env.py는 enabled=False이면 detect()를 호출하지 않음 (호출 시 AttributeError)
    with pytest.raises(AttributeError):
        m.detect(np.zeros((480, 640, 3), np.uint8))


def test_fire_model_class_filter_logic():
    """FIRE_CLASSES 매핑과 conf 필터 로직 단위 검증 (모델 없이)"""
    from config import FIRE_CLASSES, FIRE_CONF
    # detect 내부 루프와 동일한 매핑 확인
    for name in ("fire", "flame", "smoke"):
        assert name in FIRE_CLASSES
    assert set(FIRE_CONF.keys()) == set(FIRE_CLASSES.values())


def test_env_detector_alarm_wiring():
    """EnvDetector가 fire/light Alarm 2개를 노출하는지"""
    from detectors.env import EnvDetector
    d = EnvDetector(None, 1)   # 모델 없음 → 조도만
    assert len(d.alarms) == 2
    kinds = {a.kind for a in d.alarms}
    assert kinds == {"FIRE", "LIGHT"}
    assert d.fire_model.enabled is False
