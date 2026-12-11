"""추론 백엔드 선택(find_model/fallback/load_yolo) 및 CPU 스레드 config 테스트"""
import sys
from pathlib import Path

import pytest

import hardware


@pytest.fixture
def fake_root(tmp_path, monkeypatch):
    """BASE_DIR를 임시 디렉터리로 바꾸고 모델 파일을 구성한다"""
    monkeypatch.setattr(hardware, "BASE_DIR", tmp_path)
    (tmp_path / "ppe_n.pt").write_bytes(b"pt")
    (tmp_path / "fire_n.pt").write_bytes(b"pt")
    return tmp_path


def _mk_ovino(root, stem="ppe_n", complete=True):
    d = root / f"{stem}_openvino_model"
    d.mkdir(exist_ok=True)
    if complete:
        (d / f"{stem}.xml").write_text("x")
        (d / f"{stem}.bin").write_bytes(b"b")
    return d


# ---------- find_model ----------

def test_auto_pt_only(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "auto")
    monkeypatch.setattr(hardware, "HAS_NCNN", False)
    assert hardware.find_model("ppe_n") == fake_root / "ppe_n.pt"


def test_auto_ncnn_preferred(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "auto")
    monkeypatch.setattr(hardware, "HAS_NCNN", True)
    (fake_root / "ppe_n_ncnn_model").mkdir()
    assert hardware.find_model("ppe_n") == fake_root / "ppe_n_ncnn_model"


def test_openvino_selected(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "openvino")
    monkeypatch.setattr(hardware, "HAS_OPENVINO", True)
    ov = _mk_ovino(fake_root)
    assert hardware.find_model("ppe_n") == ov


def test_openvino_no_package_fallback(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "openvino")
    monkeypatch.setattr(hardware, "HAS_OPENVINO", False)
    _mk_ovino(fake_root)
    assert hardware.find_model("ppe_n") == fake_root / "ppe_n.pt"


def test_openvino_incomplete_dir_fallback(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "openvino")
    monkeypatch.setattr(hardware, "HAS_OPENVINO", True)
    _mk_ovino(fake_root, complete=False)   # xml/bin 없음
    assert hardware.find_model("ppe_n") == fake_root / "ppe_n.pt"


def test_openvino_dir_without_pt(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "openvino")
    monkeypatch.setattr(hardware, "HAS_OPENVINO", True)
    (fake_root / "ppe_n.pt").unlink()
    _mk_ovino(fake_root)
    assert hardware.find_model("ppe_n") is not None   # openvino dir 반환


def test_pytorch_backend_ignores_ovino(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "pytorch")
    monkeypatch.setattr(hardware, "HAS_OPENVINO", True)
    _mk_ovino(fake_root)
    assert hardware.find_model("ppe_n") == fake_root / "ppe_n.pt"


def test_ncnn_backend(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "ncnn")
    monkeypatch.setattr(hardware, "HAS_NCNN", True)
    (fake_root / "ppe_n_ncnn_model").mkdir()
    assert hardware.find_model("ppe_n") == fake_root / "ppe_n_ncnn_model"
    monkeypatch.setattr(hardware, "HAS_NCNN", False)
    assert hardware.find_model("ppe_n") == fake_root / "ppe_n.pt"


def test_find_model_missing_all(fake_root, monkeypatch):
    monkeypatch.setattr(hardware, "INFERENCE_BACKEND", "auto")
    monkeypatch.setattr(hardware, "HAS_NCNN", False)
    (fake_root / "ppe_n.pt").unlink()
    assert hardware.find_model("ppe_n") is None


# ---------- fallback_model / load_yolo ----------

def test_fallback_model(fake_root):
    ov = _mk_ovino(fake_root)
    assert hardware.fallback_model(ov) == fake_root / "ppe_n.pt"
    assert hardware.fallback_model(fake_root / "ppe_n.pt") is None
    (fake_root / "ppe_n.pt").unlink()
    assert hardware.fallback_model(ov) is None


def test_load_yolo_fallback(fake_root, monkeypatch):
    """변환본 로딩 실패 시 .pt로 Fallback"""
    ov = _mk_ovino(fake_root)
    calls = []

    class FakeYOLO:
        def __init__(self, p):
            calls.append(str(p))
            if "openvino" in str(p):
                raise RuntimeError("openvino init fail")
            self.names = {0: "x"}

    monkeypatch.setattr("ultralytics.YOLO", FakeYOLO)
    m = hardware.load_yolo(ov)
    assert len(calls) == 2 and calls[1].endswith("ppe_n.pt")
    assert m.names == {0: "x"}


def test_load_yolo_no_fallback_raises(fake_root, monkeypatch):
    class FakeYOLO:
        def __init__(self, p):
            raise RuntimeError("bad")

    monkeypatch.setattr("ultralytics.YOLO", FakeYOLO)
    with pytest.raises(RuntimeError):
        hardware.load_yolo(fake_root / "ppe_n.pt")


# ---------- CPU 스레드 config ----------

def test_config_threads_applied(monkeypatch):
    """config.py 값이 적용된다"""
    import torch
    monkeypatch.setattr(hardware, "CPU_THREADS", 2)
    monkeypatch.setattr(hardware, "INTEROP_THREADS", None)
    monkeypatch.setattr(hardware, "CV2_THREADS", None)
    for v in ("PBL_TORCH_THREADS", "PBL_INTEROP_THREADS", "PBL_CV2_THREADS"):
        monkeypatch.delenv(v, raising=False)
    hardware.apply_cpu_settings()
    assert torch.get_num_threads() == 2
    torch.set_num_threads(4)


def test_env_overrides_config(monkeypatch):
    """환경변수가 config.py보다 우선"""
    import torch
    monkeypatch.setattr(hardware, "CPU_THREADS", 2)
    monkeypatch.setenv("PBL_TORCH_THREADS", "3")
    monkeypatch.delenv("PBL_INTEROP_THREADS", raising=False)
    monkeypatch.delenv("PBL_CV2_THREADS", raising=False)
    hardware.apply_cpu_settings()
    assert torch.get_num_threads() == 3
    torch.set_num_threads(4)


@pytest.mark.parametrize("bad", ["abc", -1, 0, "", 1.5])
def test_bad_thread_values_ignored(monkeypatch, bad, capsys):
    import torch
    monkeypatch.setattr(hardware, "CPU_THREADS", bad)
    monkeypatch.setattr(hardware, "INTEROP_THREADS", None)
    monkeypatch.setattr(hardware, "CV2_THREADS", None)
    monkeypatch.delenv("PBL_TORCH_THREADS", raising=False)
    monkeypatch.delenv("PBL_INTEROP_THREADS", raising=False)
    monkeypatch.delenv("PBL_CV2_THREADS", raising=False)
    before = torch.get_num_threads()
    hardware.apply_cpu_settings()
    assert torch.get_num_threads() == before
