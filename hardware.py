"""하드웨어 — 웹캠 열기, 경고등 릴레이, 모델 파일 찾기"""
import platform
import shutil
import subprocess

import cv2

from config import BASE_DIR, RELAY_ON_HIGH

HAS_RELAY = shutil.which("pinctrl") is not None   # Pi에만 있음. 노트북에서는 릴레이 없이 동작

try:
    import ncnn  # noqa: F401   NCNN 변환본을 쓸 수 있는지 (Pi에서 빠름)
    HAS_NCNN = True
except ImportError:
    HAS_NCNN = False


def find_model(stem):
    """stem_ncnn_model(NCNN 사용 가능할 때) 또는 stem.pt 를 찾는다. 루트 → Su/SafeWatch-main 순서"""
    names = ([f"{stem}_ncnn_model"] if HAS_NCNN else []) + [f"{stem}.pt"]
    for d in (BASE_DIR, BASE_DIR / "Su" / "SafeWatch-main"):
        for n in names:
            if (d / n).exists():
                return d / n
    return None


def set_relay(pin, on):
    if not HAS_RELAY:
        return
    level = "dh" if (on == RELAY_ON_HIGH) else "dl"
    subprocess.run(["pinctrl", "set", str(pin), "op", level], check=False)


def open_camera(index):
    if platform.system() == "Windows":
        return cv2.VideoCapture(index, cv2.CAP_DSHOW)   # Windows에서 카메라가 빨리 열림
    return cv2.VideoCapture(index)
