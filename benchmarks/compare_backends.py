"""PyTorch CPU vs OpenVINO CPU 교차 벤치마크 드라이버.

각 백엔드를 별도 프로세스로, A→B→A→B 순서로 교차 측정해 실행 순서 편향을 줄인다.

    python -m benchmarks.compare_backends --tag backend_cmp
결과: benchmarks/results/<tag>_<ts>.json
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(backend, mode, iters=None, seconds=None):
    cmd = [sys.executable, "-m", "benchmarks.cpu_threads",
           "--torch-threads", "4", "--cv2-threads", "1",
           "--backend", backend, "--mode", mode]
    if iters:
        cmd += ["--iters", str(iters)]
    if seconds:
        cmd += ["--seconds", str(seconds)]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        print("FAILED:", " ".join(cmd)); print(r.stderr[-1500:]); return None
    line = [l for l in r.stdout.splitlines() if l.strip().startswith("{")]
    return json.loads(line[-1]) if line else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="backend_cmp")
    ap.add_argument("--reps", type=int, default=2)
    args = ap.parse_args()

    results = []
    plan = [
        ("single",     {"iters": 25}),
        ("concurrent", {"seconds": 10}),
        ("serial",     {"iters": 12}),
    ]
    for mode, kw in plan:
        for rep in range(args.reps):
            for backend in ("torch", "openvino"):
                r = run(backend, mode, **kw)
                if r:
                    r["rep"] = rep
                    results.append(r)
                    if mode == "single":
                        print(f"[done] {mode} rep{rep} {backend}: "
                              f"ppe={r['ppe']['mean']:.0f}ms fire={r['fire']['mean']:.0f}ms", flush=True)
                    elif mode == "concurrent":
                        print(f"[done] {mode} rep{rep} {backend}: "
                              f"tot={r['total_fps']:.2f}fps (ppe {r['ppe_fps']:.2f}/fire {r['fire_fps']:.2f})", flush=True)
                    else:
                        print(f"[done] {mode} rep{rep} {backend}: pair={r['serial_pair']['mean']:.0f}ms", flush=True)

    out = {"ts": time.time(), "note": "torch_threads=4 cv2=1, 교차 측정",
           "results": results}
    p = ROOT / "benchmarks" / "results" / f"{args.tag}_{int(time.time())}.json"
    p.write_text(json.dumps(out, indent=2))
    print("saved:", p)


if __name__ == "__main__":
    main()
