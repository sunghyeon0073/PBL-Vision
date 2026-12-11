"""스레드 스윕 드라이버 — 각 설정을 별도 프로세스로 실행해 결과를 모은다.

    python -m benchmarks.cpu_threads_sweep --tag cpu_threads
결과: benchmarks/results/<tag>_<ts>.json
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(args):
    cmd = [sys.executable, "-m", "benchmarks.cpu_threads"] + args
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        print("FAILED:", " ".join(args)); print(r.stderr[-2000:]); return None
    line = [l for l in r.stdout.splitlines() if l.strip().startswith("{")]
    return json.loads(line[-1]) if line else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="cpu_threads")
    ap.add_argument("--iters", type=int, default=20)
    args = ap.parse_args()

    results = []
    # 1) 단독 추론: torch {1,2,4,8} x cv2 {1,4}
    for tt in (1, 2, 4, 8):
        for cv in (1, 4):
            for mode in ("single",):
                r = run(["--torch-threads", str(tt), "--cv2-threads", str(cv),
                         "--mode", mode, "--iters", str(args.iters)])
                if r:
                    results.append(r)
                    print(f"[done] single t={tt} cv={cv} ppe={r['ppe']['mean']:.1f}ms "
                          f"fire={r['fire']['mean']:.1f}ms", flush=True)
    # 2) 동시 추론 (카메라 2대): torch {1,2,4,8}, cv2=1
    for tt in (1, 2, 4, 8):
        r = run(["--torch-threads", str(tt), "--cv2-threads", "1",
                 "--mode", "concurrent", "--seconds", "6"])
        if r:
            results.append(r)
            print(f"[done] concurrent t={tt} ppe_fps={r['ppe_fps']:.2f} "
                  f"fire_fps={r['fire_fps']:.2f} total={r['total_fps']:.2f}", flush=True)
    # 3) 직렬 추론 (카메라 1대): torch {1,2,4,8}, cv2=1
    for tt in (1, 2, 4, 8):
        r = run(["--torch-threads", str(tt), "--cv2-threads", "1",
                 "--mode", "serial", "--iters", "16"])
        if r:
            results.append(r)
            print(f"[done] serial t={tt} pair={r['serial_pair']['mean']:.1f}ms", flush=True)

    out = {"ts": time.time(), "cpu_threads_sweep": results}
    p = ROOT / "benchmarks" / "results" / f"{args.tag}_{int(time.time())}.json"
    p.write_text(json.dumps(out, indent=2))
    print("saved:", p)


if __name__ == "__main__":
    main()
