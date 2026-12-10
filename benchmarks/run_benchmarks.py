"""벤치마크 실행기 — 카메라/라즈베리파이 없이 전체 파이프라인 CPU 비용 측정

실행 (저장소 루트에서):
    python -m benchmarks.run_benchmarks --tag baseline
    python -m benchmarks.run_benchmarks --tag optimized
    python -m benchmarks.run_benchmarks --tag optimized --only hud,light,yolo

결과: benchmarks/results/latest_<tag>.json  (raw), <tag>_<ts>.json (스냅샷)
"""
import argparse
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from benchmarks.common import (bench, make_dets, make_frame, ppe_state, env_state,
                               process_stats, save_results, summarize)

WARMUP = 20
ITERS = 200
ITERS_SLOW = 50      # 모델 추론 등 느린 항목


def _reg(name, fn, warmup=WARMUP, iters=ITERS, kind="mock", note=""):
    """벤치마크 등록 데코레이터 대신 사용하는 수집기"""
    return {"name": name, "fn": fn, "warmup": warmup, "iters": iters,
            "kind": kind, "note": note}


def collect_benchmarks():
    """실행 가능한 벤치마크 목록을 반환. import 실패 항목은 note에 기록."""
    benches = []
    frame = make_frame()
    dets = make_dets()
    dets_many = make_dets(n_persons=6, n_helmets=6, n_vests=6, n_fire=3)

    # ---------- HUD 렌더링 ----------
    import hud
    import safety_alarm  # side_by_side 용

    def b_hud_draw():
        return hud.draw(frame, dets, ppe_state())

    def b_hud_draw_alarm():
        return hud.draw(frame, dets, ppe_state(alarm_on=True,
                                               reasons=["안전모 미착용", "안전조끼 미착용"]))

    def b_hud_draw_many():
        return hud.draw(frame, dets_many, ppe_state(persons=6))

    env_dets = [(n, c, b) for n, c, b in dets if n in ("fire", "smoke")]

    def b_hud_env():
        return hud.draw_env(frame, env_dets, env_state())

    def b_hud_env_alarm():
        return hud.draw_env(frame, env_dets,
                            env_state(alarm_on=True, reasons=["화재 감지"], brightness=30.0))

    def b_no_signal():
        return hud.no_signal(0, "PPE MONITOR")

    def b_switch_hint():
        return hud.switch_hint(frame.copy(), "클릭: 화재·연기 감지로 전환", "CLICK")

    benches += [
        _reg("hud_draw", b_hud_draw, note="PPE 화면 HUD (한글 폰트 사용 시)"),
        _reg("hud_draw_alarm", b_hud_draw_alarm),
        _reg("hud_draw_many_dets", b_hud_draw_many, iters=100),
        _reg("hud_draw_env", b_hud_env),
        _reg("hud_draw_env_alarm", b_hud_env_alarm),
        _reg("hud_no_signal", b_no_signal),
        _reg("hud_switch_hint", b_switch_hint),
    ]

    # ---------- 화면 합성 ----------
    v1 = hud.draw(frame, dets, ppe_state())
    v2 = hud.draw_env(frame, env_dets, env_state())

    def b_side_by_side():
        return safety_alarm.side_by_side([v1, v2])

    def b_side_by_side_1cam():
        return safety_alarm.side_by_side([v1, v1])

    benches += [
        _reg("compose_2cam", b_side_by_side),
        _reg("compose_1cam_dup", b_side_by_side_1cam),
    ]

    # ---------- 후처리 ----------
    from detectors.ppe import check_violation
    pv = [("Person", [50, 100, 170, 400]), ("Hardhat", [80, 80, 140, 140]),
          ("Safety Vest", [70, 200, 150, 380]),
          ("NO-Hardhat", [300, 100, 420, 400])]
    pv_many = pv * 6

    def b_check_violation():
        return check_violation(pv)

    def b_check_violation_many():
        return check_violation(pv_many)

    benches += [
        _reg("check_violation", b_check_violation),
        _reg("check_violation_many", b_check_violation_many),
    ]

    # ---------- 조도 ----------
    from detectors.light import LightMeter
    meter = LightMeter()
    meter.check(frame)  # 워밍업으로 EMA 초기화

    def b_light_check():
        return meter.check(frame)

    benches.append(_reg("light_check", b_light_check))

    # ---------- Alarm ----------
    from alarm import Alarm
    alarm = Alarm("PPE", 5, 15)

    def b_alarm_update():
        alarm.update(False, [])
        return alarm

    benches.append(_reg("alarm_update", b_alarm_update))

    # ---------- JPEG / 스냅샷 ----------
    import cv2
    import numpy as np

    def b_jpeg_encode():
        ok, buf = cv2.imencode(".jpg", v1)
        return ok

    tmp = Path(tempfile.mkdtemp())
    log_jpg = tmp / "bench.jpg"

    def b_jpeg_encode_write():
        ok, buf = cv2.imencode(".jpg", v1)
        log_jpg.write_bytes(buf.tobytes())
        return ok

    benches += [
        _reg("jpeg_encode", b_jpeg_encode),
        _reg("jpeg_encode_write", b_jpeg_encode_write),
    ]

    # ---------- 이벤트 처리 ----------
    import events
    import ledger
    import ledger_hook
    from alarm import Alarm as _Alarm

    # 기록 부작용을 tmp로 격리 (record_event의 db_path 기본값은 def 시점 바인딩)
    import functools
    events.LOG_DIR = tmp
    orig_record = ledger.record_event
    ledger.record_event = functools.partial(
        orig_record, db_path=tmp / "bench_ledger.db")
    ledger_hook.ledger = ledger
    orig_kakao = ledger_hook.kakao_notify
    ledger_hook.kakao_notify = None      # 해시 전송 스레드 시작 방지
    orig_ev_kakao = events.kakao_notify
    events.kakao_notify = None           # 카카오 네트워크 호출 방지

    f, writer = events.open_log()
    if hasattr(events, "start_recorder"):
        events.start_recorder(writer, f)
    snap_alarm = _Alarm("PPE", 5, 15)
    snap_alarm.on = True
    snap_alarm.start = time.time() - 3
    snap_alarm.reasons = ["안전모 미착용"]

    def b_save_snapshot():
        return events.save_snapshot(v1, snap_alarm, writer, f)

    benches.append(_reg("save_snapshot", b_save_snapshot, iters=50,
                        note="JPEG 인코딩+파일 쓰기+CSV (async 이전의 동기 비용)"))

    def b_handle_event():
        return events.handle_event(snap_alarm, "SNAP", v1, writer, f)

    benches.append(_reg("handle_event_enqueue", b_handle_event, iters=100,
                        note="이벤트 1건 처리 진입점 비용 (async 변경 후에는 큐 투입 비용)"))

    if hasattr(events, "_process_event"):
        # async 이후 실제 작업은 레코더 스레드가 수행 — 그 비용을 별도 측정
        def b_process_event():
            return events._process_event(snap_alarm, "SNAP", v1, writer, f,
                                         time.time(), ["안전모 미착용"])
        benches.append(_reg("recorder_process_item", b_process_event, iters=50,
                            note="레코더 스레드가 이벤트 1건 처리하는 비용 (async 이후)"))

    def _cleanup():
        if hasattr(events, "shutdown"):
            events.shutdown()
        try:
            ledger_hook.close()      # 장부 워커/해시 전송 스레드 정리 (데몬 아니므로 필요)
        except Exception:
            pass
        f.close()
        ledger.record_event = orig_record
        ledger_hook.kakao_notify = orig_kakao
        events.kakao_notify = orig_ev_kakao

    # ---------- 합성 단일캠 파이프라인 (YOLO 제외, 나머지 전부) ----------
    from detectors.light import LightMeter as _LM
    meter2 = _LM()

    def b_pipeline_1cam():
        # 한 프레임: PPE 후처리+HUD, ENV 조도+HUD, 합성
        _, reasons = check_violation(pv)
        v_a = hud.draw(frame, [(n, 0.8, b) for n, b in pv], ppe_state(persons=1))
        dark, _ = meter2.check(frame)
        v_b = hud.draw_env(frame, env_dets, env_state(brightness=meter2.brightness))
        return safety_alarm.side_by_side([v_a, v_b])

    benches.append(_reg("pipeline_1cam_no_yolo", b_pipeline_1cam, iters=100,
                        note="합성 프레임 기준 PPE후처리+조도+HUD2회+합성 (추론 제외)"))

    # ---------- 실제 YOLO 추론 (모델 있는 경우만) ----------
    try:
        from ultralytics import YOLO
        import hardware
        for stem, bench_name in (("ppe_n", "yolo_ppe_predict"), ("fire_n", "yolo_fire_predict")):
            path = hardware.find_model(stem)
            if path is None:
                benches.append(_reg(bench_name, None, kind="skipped",
                                    note=f"{stem} 모델 없음 — 미측정"))
                continue
            model = YOLO(str(path))
            yolo_frame = make_frame(seed=42)

            def make_b(m=model, fr=yolo_frame):
                def _b():
                    return m.predict(fr, imgsz=640, conf=0.3, verbose=False)[0]
                return _b

            benches.append(_reg(bench_name, make_b(), warmup=5, iters=ITERS_SLOW,
                                kind="real_model",
                                note=f"{path.name} 실제 모델, CPU, imgsz=640, conf=0.3"))
    except Exception as e:
        benches.append(_reg("yolo_inference", None, kind="skipped",
                            note=f"ultralytics/torch 사용 불가: {e}"))

    return benches, _cleanup


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="run", help="결과 태그 (baseline/optimized 등)")
    ap.add_argument("--only", default="", help="쉼표 구분 이름 필터")
    ap.add_argument("--iters", type=int, default=0, help="반복 횟수 재정의")
    args = ap.parse_args()

    only = set(args.only.split(",")) if args.only else None
    benches, cleanup = collect_benchmarks()
    results = {}
    meta = {"python": sys.version.split()[0], "iters": ITERS,
            "cpu_count": __import__("os").cpu_count(),
            "platform": sys.platform}

    for b in benches:
        if only and b["name"] not in only and not any(
                k in b["name"] for k in only if k):
            continue
        if b["fn"] is None:
            results[b["name"]] = {"status": "skipped", "kind": b["kind"], "note": b["note"]}
            print(f"[SKIP] {b['name']}: {b['note']}")
            continue
        iters = args.iters or b["iters"]
        t0 = process_stats()
        times = bench(b["fn"], warmup=b["warmup"], iters=iters)
        t1 = process_stats()
        stats = summarize(times)
        stats.update({"status": "ok", "kind": b["kind"], "note": b["note"],
                      "iters": iters, "warmup": b["warmup"],
                      "cpu_before": t0, "cpu_after": t1})
        results[b["name"]] = stats
        print(f"[OK] {b['name']}: mean={stats['mean_ms']:.3f}ms "
              f"p95={stats['p95_ms']:.3f}ms fps={stats['fps']:.0f} ({b['kind']})")

    path = save_results(args.tag, results, meta)
    print(f"\n결과 저장: {path}")
    cleanup()


if __name__ == "__main__":
    main()
