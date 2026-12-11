"""YOLO .pt → OpenVINO FP32 변환 스크립트 (Ultralytics 공식 export 사용)

사용법 (프로젝트 venv에서):
    pip install -r requirements-openvino.txt
    python tools/export_openvino.py            # ppe_n, fire_n 모두 변환
    python tools/export_openvino.py ppe_n      # 한 모델만

- 원본 .pt는 수정하지 않는다.
- INT8/FP16 양자화, 해상도 변경은 적용하지 않는다 (imgsz=640 유지).
- 변환 결과: <stem>_openvino_model/ (예: ppe_n_openvino_model/ppe_n.xml + .bin)
"""
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MODELS = ["ppe_n", "fire_n"]
IMGSZ = 640   # config.py IMGSZ와 동일 — 변경 금지


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    targets = sys.argv[1:] or MODELS
    try:
        import ultralytics
        import openvino as ov
    except ImportError as e:
        print(f"필요 패키지 없음: {e}\n먼저 실행: pip install -r requirements-openvino.txt")
        return 1

    print(f"ultralytics {ultralytics.__version__} / openvino {ov.__version__} / python {sys.version.split()[0]}")
    ok = True
    for stem in targets:
        src = ROOT / f"{stem}.pt"
        dst = ROOT / f"{stem}_openvino_model"
        if not src.exists():
            print(f"[skip] {src.name} 없음")
            ok = False
            continue
        if (dst / f"{stem}.xml").exists() and (dst / f"{stem}.bin").exists():
            print(f"[skip] {dst.name} 이미 존재 — 재변환하려면 폴더를 삭제하세요")
            continue
        print(f"[변환] {src.name} → {dst.name} (imgsz={IMGSZ}, FP32)")
        # 'python -m ultralytics'는 지원되지 않으므로 yolo CLI 사용
        yolo = Path(sys.executable).parent / ("yolo.exe" if sys.platform == "win32" else "yolo")
        r = subprocess.run([str(yolo), "export", f"model={src}",
                            "format=openvino", f"imgsz={IMGSZ}"], cwd=ROOT)
        if r.returncode != 0 or not (dst / f"{stem}.xml").exists():
            print(f"[실패] {stem} 변환 실패 (exit={r.returncode})")
            ok = False
            continue
        # 로딩 검증
        try:
            from ultralytics import YOLO
            m = YOLO(str(dst))
            n = len(m.names)
            print(f"[성공] {dst.relative_to(ROOT)} — 클래스 {n}개, 로딩 확인")
        except Exception as e:
            print(f"[경고] 변환은 됐으나 로딩 검증 실패: {e}")
            ok = False
        print(f"       원본 sha256: {sha256(src)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
