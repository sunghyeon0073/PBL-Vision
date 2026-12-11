"""하드웨어 — 웹캠 열기, 경고등 릴레이, 모델 파일 찾기"""
import platform
import shutil
import subprocess
from pathlib import Path

import cv2

from config import (BASE_DIR, CPU_THREADS, CV2_THREADS, INFERENCE_BACKEND,
                    INTEROP_THREADS, RELAY_ON_HIGH)

HAS_RELAY = shutil.which("pinctrl") is not None   # Pi에만 있음. 노트북에서는 릴레이 없이 동작

try:
    import ncnn  # noqa: F401   NCNN 변환본을 쓸 수 있는지 (Pi에서 빠름)
    HAS_NCNN = True
except ImportError:
    HAS_NCNN = False

try:
    import openvino  # noqa: F401   OpenVINO 변환본을 쓸 수 있는지 (PC CPU 가속)
    HAS_OPENVINO = True
except ImportError:
    HAS_OPENVINO = False


def _openvino_dir(stem):
    """완전한 OpenVINO 변환본 디렉터리(<stem>_openvino_model, .xml+.bin 존재)면 경로 반환"""
    d = BASE_DIR / f"{stem}_openvino_model"
    if (d / f"{stem}.xml").exists() and (d / f"{stem}.bin").exists():
        return d
    return None


def find_model(stem):
    """config.INFERENCE_BACKEND에 따라 모델 경로를 고른다. 없으면 가능한 대안으로 Fallback.

    우선순위:
      "pytorch"  → <stem>.pt 만
      "openvino" → <stem>_openvino_model (openvino 패키지+변환본 필요, 없으면 .pt)
      "ncnn"     → <stem>_ncnn_model (ncnn 패키지 필요, 없으면 .pt)
      "auto"     → ncnn(Pi) > .pt — OpenVINO는 정확도 검증 전까지 자동 선택하지 않는다
    """
    backend = INFERENCE_BACKEND
    pt = BASE_DIR / f"{stem}.pt"
    ncnn_dir = BASE_DIR / f"{stem}_ncnn_model"

    if backend == "pytorch":
        return pt if pt.exists() else None
    if backend == "openvino":
        ov = _openvino_dir(stem)
        if ov is not None and HAS_OPENVINO:
            return ov
        reason = "OpenVINO 패키지 없음" if not HAS_OPENVINO else \
            f"{stem}_openvino_model 없음/불완전"
        print(f"[모델] {stem}: {reason} → {pt.name} 사용")
        return pt if pt.exists() else None
    if backend == "ncnn":
        if HAS_NCNN and ncnn_dir.is_dir():
            return ncnn_dir
        print(f"[모델] {stem}: NCNN 사용 불가 → {pt.name} 사용")
        return pt if pt.exists() else None
    # auto — 기존 정책 유지: NCNN 변환본이 있고 패키지가 있으면 NCNN, 아니면 PyTorch
    if HAS_NCNN and ncnn_dir.is_dir():
        return ncnn_dir
    return pt if pt.exists() else None


def fallback_model(path):
    """변환본(openvino/ncnn) 경로면 같은 이름의 .pt 경로를, .pt거나 없으면 None을 반환"""
    p = Path(path)
    for suffix in ("_openvino_model", "_ncnn_model"):
        if p.name.endswith(suffix):
            cand = BASE_DIR / f"{p.name[:-len(suffix)]}.pt"
            return cand if cand.exists() else None
    return None


def load_yolo(path, fallback=None):
    """YOLO 모델을 로드한다. 실패하면 fallback 경로로 한 번 더 시도한다."""
    from ultralytics import YOLO
    try:
        return YOLO(str(path))
    except Exception as e:
        fb = fallback if fallback is not None else fallback_model(path)
        if fb is None:
            raise
        print(f"[모델] {path} 로딩 실패({type(e).__name__}: {e}) → {fb.name} 으로 대체")
        return YOLO(str(fb))


def set_relay(pin, on):
    if not HAS_RELAY:
        return
    level = "dh" if (on == RELAY_ON_HIGH) else "dl"
    subprocess.run(["pinctrl", "set", str(pin), "op", level], check=False)


def open_camera(index):
    if platform.system() == "Windows":
        return cv2.VideoCapture(index, cv2.CAP_DSHOW)   # Windows에서 카메라가 빨리 열림
    return cv2.VideoCapture(index)


def _thread_value(env_name, cfg_value, label):
    """스레드 설정값을 검증한다. 우선순위: 환경변수 > config.py > None(미설정).

    반환: 적용할 양의 정수 또는 None. 잘못된 값은 경고 후 None.
    """
    import os
    raw = os.environ.get(env_name)
    src = f"환경변수 {env_name}"
    if raw is None or raw == "":
        raw, src = cfg_value, "config.py"
    if raw is None:
        return None
    try:
        f = float(raw)
        n = int(f)
    except (TypeError, ValueError):
        print(f"[CPU] {label} 값이 숫자가 아닙니다({src}={raw!r}) — 무시하고 기본값 유지")
        return None
    if f != n:
        print(f"[CPU] {label} 값이 정수가 아닙니다({src}={raw!r}) — 무시하고 기본값 유지")
        return None
    cores = os.cpu_count() or 1
    if n <= 0:
        print(f"[CPU] {label} 값이 0 이하입니다({src}={n}) — 무시하고 기본값 유지")
        return None
    if n > cores:
        print(f"[CPU] {label}={n}이 논리 코어 수({cores})보다 큽니다 — 설정하지만 비효율일 수 있습니다")
    return n


def apply_cpu_settings():
    """CPU 스레드 수를 한 번만 적용한다 (모델 로딩·추론 시작 전, main() 초반 호출).

    우선순위: 환경변수(PBL_TORCH_THREADS 등) > config.py(CPU_THREADS 등) > 라이브러리 기본값.
    카메라 2대 모드에서 두 감지 스레드가 torch 스레드 풀을 공유하므로,
    물리 코어 수를 카메라 수로 나누는 자동 설정은 측정상 이득이 없어 적용하지 않는다
    (benchmarks/cpu_threads_sweep 결과 — docs/CPU_OPTIMIZATION_REPORT.md 4절).
    """
    try:
        import torch
        n = _thread_value("PBL_TORCH_THREADS", CPU_THREADS, "torch 스레드")
        if n:
            torch.set_num_threads(n)
        m = _thread_value("PBL_INTEROP_THREADS", INTEROP_THREADS, "torch inter-op 스레드")
        if m:
            try:
                torch.set_num_interop_threads(m)
            except RuntimeError as e:
                print(f"[CPU] inter-op 스레드 설정 실패(이미 병렬 작업 시작): {e}")
    except ImportError:
        pass
    n = _thread_value("PBL_CV2_THREADS", CV2_THREADS, "OpenCV 스레드")
    if n:
        cv2.setNumThreads(n)
