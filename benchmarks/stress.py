"""장시간 실행 안정성 스트레스 테스트 — 카메라/모델 없이 메인 루프 상당 부분을 반복한다.

실행: python -m benchmarks.stress --minutes 10
주기적으로 psutil로 CPU/RAM/스레드 수를 기록하고, HUD 캐시 크기·이벤트 큐 크기도 출력한다.
결과: benchmarks/results/stress_<ts>.json
"""
import argparse
import json
import queue
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--interval", type=float, default=30.0, help="샘플링 주기(초)")
    args = ap.parse_args()

    import cv2
    import numpy as np
    import psutil

    import hud
    import safety_alarm
    from benchmarks.common import make_dets, make_frame, ppe_state
    from events import _RECORDER_Q, handle_event
    from detectors.light import LightMeter

    proc = psutil.Process()
    frame = make_frame()
    dets = make_dets()
    state = ppe_state()
    light = LightMeter()
    lm_frame = cv2.resize(frame, (160, 120))
    gray = cv2.cvtColor(lm_frame, cv2.COLOR_BGR2GRAY)

    # 레코더 스레드 흉내: 가끔 이벤트를 넣어 큐/스레드 동작을 검증
    import events as events_mod
    events_mod.start_recorder(None, None)  # writer/f 없이 — 처리 시 건너뜀
    ev_q = queue.Queue()

    samples = []
    t_end = time.time() + args.minutes * 60
    iters = 0
    last_sample = time.time()

    while time.time() < t_end:
        # HUD 2종 + 조도 + 합성 + 이벤트 큐 투입을 반복 (추론 제외 파이프라인)
        v1 = hud.draw(frame, dets, state)
        v2 = hud.draw_env(frame, [("fire", 0.6, [0, 0, 100, 100])], {"alarm": False, "reasons": [],
                                    "progress": 0, "fps": 10, "ms": 50, "camera": 1,
                                    "events": 0, "alarm_sec": 0, "brightness": 100.0,
                                    "dark_level": 60, "fire_enabled": True})
        safety_alarm.side_by_side([v1, v2])
        light.check(gray) if False else None  # check는 BGR 입력 — frame 그대로 사용
        light.check(frame)
        # 1초에 1건꼴로 가상 이벤트 큐에 넣기 (실제 레코더 큐와 별개)
        if iters % 60 == 0:
            ev_q.put(("PPE", "ON", v1))
            while not ev_q.empty():
                ev_q.get()
        iters += 1

        now = time.time()
        if now - last_sample >= args.interval:
            last_sample = now
            samples.append({
                "t": round(now - (t_end - args.minutes * 60), 1),
                "rss_mb": round(proc.memory_info().rss / 1e6, 1),
                "cpu_pct": proc.cpu_percent(interval=None),
                "threads": proc.num_threads(),
                "sprite_cache": len(hud._sprite_cache),
                "recorder_q": _RECORDER_Q.qsize(),
                "iters": iters,
            })
            print(samples[-1], flush=True)

    out = ROOT / "benchmarks" / "results" / f"stress_{int(time.time())}.json"
    out.write_text(json.dumps({"minutes": args.minutes, "iters": iters, "samples": samples}, indent=2))
    print("saved:", out, "| total iters:", iters)


if __name__ == "__main__":
    main()
