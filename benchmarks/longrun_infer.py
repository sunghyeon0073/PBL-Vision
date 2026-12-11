"""실제 YOLO 추론 포함 장시간 안정성 테스트.

두 백엔드(torch/openvino)를 각각 --seconds 동안 동시 추론(카메라 2대 모사)하며
RSS/CPU%/스레드 수/지연 분포를 주기적으로 기록한다.

    python -m benchmarks.longrun_infer --backend openvino --seconds 600
결과: benchmarks/results/longrun_<backend>_<ts>.json
"""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["torch", "openvino"], required=True)
    ap.add_argument("--seconds", type=float, default=600)
    ap.add_argument("--interval", type=float, default=60)
    args = ap.parse_args()

    import cv2
    import numpy as np
    import psutil
    import torch
    from ultralytics import YOLO
    from config import IMGSZ

    ppe = YOLO(str(ROOT / ("ppe_n_openvino_model" if args.backend == "openvino" else "ppe_n.pt")))
    fire = YOLO(str(ROOT / ("fire_n_openvino_model" if args.backend == "openvino" else "fire_n.pt")))
    pf = [i for i, n in ppe.names.items() if n in
          ("Person", "Hardhat", "Safety Vest", "NO-Hardhat", "NO-Safety Vest")]
    ff = [i for i, n in fire.names.items() if n.lower() in ("fire", "flame", "smoke")]

    frames = []
    for name in ("bus.jpg", "zidane.jpg"):
        p = ROOT / "benchmarks" / "assets" / name
        if p.exists():
            img = cv2.resize(cv2.imread(str(p)), (640, 480))
            frames += [img, np.flipud(img)]
    if not frames:
        frames = [np.random.randint(0, 255, (480, 640, 3), dtype=np.uint8)]

    proc = psutil.Process()
    counts = {"ppe": 0, "fire": 0, "err": 0}
    lat = {"ppe": [], "fire": []}
    stop = threading.Event()

    def worker(model, ids, conf, key):
        i = 0
        while not stop.is_set():
            f = frames[i % len(frames)]
            i += 1
            t = time.perf_counter()
            try:
                model.predict(f, imgsz=IMGSZ, conf=conf, classes=ids, verbose=False)
                lat[key].append((time.perf_counter() - t) * 1000)
                counts[key] += 1
            except Exception:
                counts["err"] += 1
                time.sleep(0.5)

    threads = [
        threading.Thread(target=worker, args=(ppe, pf, 0.30, "ppe"), daemon=True),
        threading.Thread(target=worker, args=(fire, ff, 0.40, "fire"), daemon=True),
    ]
    for t in threads:
        t.start()

    samples = []
    t0 = time.time()
    last = t0
    while time.time() - t0 < args.seconds:
        time.sleep(min(5, args.seconds - (time.time() - t0)))
        now = time.time()
        if now - last >= args.interval:
            last = now
            def pct(a, q):
                if not a:
                    return None
                s = sorted(a); return round(s[min(len(s) - 1, int(len(s) * q))], 1)
            for k in ("ppe", "fire"):
                lat[k] = lat[k][-500:]   # 최근 500개만 유지 (메모리 상한)
            samples.append({
                "t": round(now - t0, 1),
                "rss_mb": round(proc.memory_info().rss / 1e6, 1),
                "cpu_pct": proc.cpu_percent(interval=None),
                "threads": proc.num_threads(),
                "counts": dict(counts),
                "ppe_p95": pct(lat["ppe"], 0.95), "fire_p95": pct(lat["fire"], 0.95),
                "torch_threads": torch.get_num_threads(),
            })
            print(samples[-1], flush=True)

    stop.set()
    for t in threads:
        t.join(timeout=10)
    out = ROOT / "benchmarks" / "results" / f"longrun_{args.backend}_{int(time.time())}.json"
    out.write_text(json.dumps({"backend": args.backend, "seconds": args.seconds,
                               "samples": samples, "final_counts": counts}, indent=2))
    print("saved:", out)


if __name__ == "__main__":
    main()
