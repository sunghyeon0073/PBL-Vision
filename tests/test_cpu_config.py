"""CPU 스레드 설정(apply_cpu_settings) 테스트 — 환경변수 기반, 기본값 불변"""
import os

import pytest


def test_apply_cpu_settings_no_env(monkeypatch):
    """환경변수가 없으면 torch 스레드 수를 바꾸지 않는다"""
    import torch
    from hardware import apply_cpu_settings
    for v in ("PBL_TORCH_THREADS", "PBL_INTEROP_THREADS", "PBL_CV2_THREADS"):
        monkeypatch.delenv(v, raising=False)
    before = torch.get_num_threads()
    apply_cpu_settings()
    assert torch.get_num_threads() == before


def test_apply_cpu_settings_torch_threads(monkeypatch):
    import torch
    from hardware import apply_cpu_settings
    monkeypatch.setenv("PBL_TORCH_THREADS", "2")
    monkeypatch.delenv("PBL_INTEROP_THREADS", raising=False)
    monkeypatch.delenv("PBL_CV2_THREADS", raising=False)
    apply_cpu_settings()
    assert torch.get_num_threads() == 2
    torch.set_num_threads(max(1, os.cpu_count() // 2))   # 원복 (테스트 격리)


def test_apply_cpu_settings_bad_value(monkeypatch):
    """잘못된 값은 무시하고 기본값을 유지한다"""
    import torch
    from hardware import apply_cpu_settings
    monkeypatch.setenv("PBL_TORCH_THREADS", "abc")
    monkeypatch.delenv("PBL_INTEROP_THREADS", raising=False)
    monkeypatch.delenv("PBL_CV2_THREADS", raising=False)
    before = torch.get_num_threads()
    apply_cpu_settings()
    assert torch.get_num_threads() == before


def test_apply_cpu_settings_cv2(monkeypatch):
    import cv2
    from hardware import apply_cpu_settings
    monkeypatch.delenv("PBL_TORCH_THREADS", raising=False)
    monkeypatch.delenv("PBL_INTEROP_THREADS", raising=False)
    monkeypatch.setenv("PBL_CV2_THREADS", "1")
    apply_cpu_settings()
    assert cv2.getNumThreads() == 1
    cv2.setNumThreads(0)
