"""벤치마크 공통 도구 — 통계, 타이머, 측정 결과 기록

사용:
    python -m benchmarks.run_benchmarks --tag baseline
    python -m benchmarks.run_benchmarks --tag optimized --only hud,yolo
    python -m benchmarks.compare baseline optimized
"""
import json
import statistics
import time
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def pct(values, q):
    """q 분위수 (nearest-rank 방식, numpy 없이)"""
    if not values:
        return 0.0
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round(q * (len(s) - 1)))))
    return s[k]


def summarize(times_ms):
    """초 단위 시간 리스트 -> 통계 dict (모두 ms)"""
    t = [x * 1000 for x in times_ms]
    return {
        "n": len(t),
        "mean_ms": statistics.fmean(t),
        "p50_ms": pct(t, 0.50),
        "p95_ms": pct(t, 0.95),
        "p99_ms": pct(t, 0.99),
        "min_ms": min(t),
        "max_ms": max(t),
        "fps": 1000.0 / statistics.fmean(t) if statistics.fmean(t) > 0 else 0.0,
    }


def bench(fn, warmup=20, iters=200):
    """fn()을 warmup+iters회 실행하고 초 단위 시간 리스트를 반환"""
    for _ in range(warmup):
        fn()
    times = []
    for _ in range(iters):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    return times


def process_stats():
    """현재 프로세스 CPU%/메모리 스냅샷 (psutil, 없으면 None)"""
    try:
        import psutil
        p = psutil.Process()
        return {
            "cpu_percent": p.cpu_percent(interval=0.1),
            "mem_rss_mb": p.memory_info().rss / (1024 * 1024),
            "mem_vms_mb": p.memory_info().vms / (1024 * 1024),
            "threads": p.num_threads(),
        }
    except Exception:
        return None


def make_frame(w=640, h=480, seed=0):
    """결정적 합성 프레임 (재현 가능한 벤치마크 입력)"""
    import numpy as np
    rng = np.random.default_rng(seed)
    return rng.integers(0, 255, (h, w, 3), dtype=np.uint8)


def make_dets(n_persons=2, n_helmets=2, n_vests=2, n_fire=1):
    """HUD/후처리용 결정적 검출 결과"""
    dets = []
    for i in range(n_persons):
        x = 50 + i * 200
        dets.append(("Person", 0.9, [x, 100, x + 120, 400]))
        dets.append(("Hardhat", 0.8, [x + 30, 80, x + 90, 140]))
        dets.append(("Safety Vest", 0.8, [x + 20, 200, x + 100, 380]))
    for i in range(n_fire):
        dets.append(("fire", 0.7, [300 + i * 50, 350, 380 + i * 50, 420]))
    return dets


def ppe_state(alarm_on=False, reasons=None, persons=2, helmet=True, vest=True):
    return {
        "title": "PPE MONITOR",
        "alarm": alarm_on,
        "reasons": reasons or [],
        "progress": 0.4,
        "fps": 30.0,
        "ms": 42.0,
        "camera": 0,
        "events": 3,
        "alarm_sec": 12.5,
        "persons": persons,
        "helmet": helmet,
        "vest": vest,
    }


def env_state(alarm_on=False, reasons=None, brightness=120.0):
    return {
        "alarm": alarm_on,
        "reasons": reasons or [],
        "progress": 0.4,
        "checking": "fire",
        "fps": 30.0,
        "ms": 55.0,
        "camera": 1,
        "events": 2,
        "alarm_sec": 8.0,
        "brightness": brightness,
        "dark_level": 60,
        "fire_enabled": True,
    }


def save_results(tag, results, meta=None):
    RESULTS_DIR.mkdir(exist_ok=True)
    payload = {
        "tag": tag,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "meta": meta or {},
        "results": results,
    }
    path = RESULTS_DIR / f"{tag}_{int(time.time())}.json"
    latest = RESULTS_DIR / f"latest_{tag}.json"
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    path.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")
    return path


def load_results(tag):
    path = RESULTS_DIR / f"latest_{tag}.json"
    if not path.exists():
        # 최신 타임스탬프 파일 fallback
        files = sorted(RESULTS_DIR.glob(f"{tag}_*.json"))
        if not files:
            return None
        path = files[-1]
    return json.loads(path.read_text(encoding="utf-8"))
