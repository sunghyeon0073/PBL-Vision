"""CPU 스레드 수 스윕 벤치마크 — subprocess로 실행해 스레드 설정을 분리한다.

실행:
    python -m benchmarks.cpu_threads --torch-threads 4 --cv2-threads 1 --mode single
    python -m benchmarks.cpu_threads --torch-threads 4 --mode concurrent
    python -m benchmarks.cpu_threads --torch-threads 4 --mode serial

mode:
    single     : PPE / fire 모델 각각 단독 predict 반복
    concurrent : PPE+fire 두 스레드가 동시에 predict (카메라 2대 모드)
    serial     : 한 스레드가 PPE→fire 순차 predict (카메라 1대 모드)

결과 JSON을 stdout에 출력한다.
"""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from benchmarks.common import make_frame
from config import IMGSZ


def _bench(fn, warmup, iters):
    for _ in range(warmup):
        fn()
    ts = []
    for _ in range(iters):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1000)
    ts.sort()
    n = len(ts)
    return {"mean": sum(ts) / n, "p50": ts[n // 2], "p95": ts[int(n * 0.95)],
            "min": ts[0], "max": ts[-1], "iters": n}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--torch-threads", type=int, required=True)
    ap.add_argument("--cv2-threads", type=int, default=1)
    ap.add_argument("--mode", choices=["single", "concurrent", "serial"], required=True)
    ap.add_argument("--backend", choices=["torch", "openvino"], default="torch",
                    help="openvino면 *_openvino_model 디렉터리를 로드")
    ap.add_argument("--iters", type=int, default=30)
    ap.add_argument("--seconds", type=float, default=6.0, help="concurrent 모드 측정 시간")
    args = ap.parse_args()

    import cv2
    import torch
    torch.set_num_threads(args.torch_threads)
    # inter-op 스레드는 건드리지 않는다 — 측정상 기본값(물리코어 수) 유지가 안전
    cv2.setNumThreads(args.cv2_threads)

    from ultralytics import YOLO
    frame = make_frame()
    suffix = "_openvino_model" if args.backend == "openvino" else ".pt"
    ppe_path = str(ROOT / ("ppe_n" + suffix)) if args.backend == "openvino" else str(ROOT / "ppe_n.pt")
    fire_path = str(ROOT / ("fire_n" + suffix)) if args.backend == "openvino" else str(ROOT / "fire_n.pt")
    ppe = YOLO(ppe_path)
    fire = YOLO(fire_path)
    ppe_ids = [i for i, n in ppe.names.items() if n in
               ("Person", "Hardhat", "Safety Vest", "NO-Hardhat", "NO-Safety Vest")]
    fire_ids = [i for i, n in fire.names.items() if n.lower() in ("fire", "flame", "smoke")]

    def ppe_once():
        ppe.predict(frame, imgsz=IMGSZ, conf=0.30, classes=ppe_ids, verbose=False)

    def fire_once():
        fire.predict(frame, imgsz=IMGSZ, conf=0.40, classes=fire_ids, verbose=False)

    out = {"torch_threads": args.torch_threads, "cv2_threads": args.cv2_threads,
           "torch_actual": torch.get_num_threads(), "mode": args.mode,
           "backend": args.backend}

    if args.mode == "single":
        out["ppe"] = _bench(ppe_once, 5, args.iters)
        out["fire"] = _bench(fire_once, 5, args.iters)
    elif args.mode == "serial":
        def both():
            ppe_once()
            fire_once()
        out["serial_pair"] = _bench(both, 3, max(8, args.iters // 2))
    else:  # concurrent — 두 모델이 각자 스레드에서 초당 처리량 측정
        ppe_once(); fire_once()   # 워밍업 — 앱의 detector init 워밍업과 동일 조건
        counts = {"ppe": 0, "fire": 0}
        stop = threading.Event()

        def worker(fn, key):
            while not stop.is_set():
                fn()
                counts[key] += 1

        t1 = threading.Thread(target=worker, args=(ppe_once, "ppe"), daemon=True)
        t2 = threading.Thread(target=worker, args=(fire_once, "fire"), daemon=True)
        t1.start(); t2.start()
        time.sleep(args.seconds)
        stop.set()
        t1.join(); t2.join()
        out["ppe_fps"] = counts["ppe"] / args.seconds
        out["fire_fps"] = counts["fire"] / args.seconds
        out["total_fps"] = sum(counts.values()) / args.seconds

    try:
        import psutil
        out["rss_mb"] = round(psutil.Process().memory_info().rss / 1e6, 1)
    except ImportError:
        pass
    print(json.dumps(out))


if __name__ == "__main__":
    main()
