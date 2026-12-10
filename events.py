"""기록 / 알림 — 경보 이벤트가 오면 사진·CSV를 남기고 카카오톡을 보낸다

구조 (2026-12 최적화):
- handle_event()는 이벤트를 큐에 넣기만 한다 → 메인 루프가 JPEG 인코딩/디스크 I/O로 멈추지 않는다.
- 단일 레코더 스레드(_recorder_loop)가 FIFO로 처리 → CSV 기록 순서와 장부 제출 순서가 이벤트 순서와 같다.
- 카카오 알림은 단일 워커 스레드(_notify_pool)로 직렬화 → 이벤트마다 스레드를 만들지 않는다.
- 큐는 최대 512건. 가득 차면 생산자(메인 루프)가 기다린다 — 경보를 폐기하지 않고 역압만 준다.
- 종료 시 shutdown()이 남은 이벤트를 모두 처리한 뒤 반환한다.
"""
import csv
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import cv2

import ledger_hook
from config import ALERT_TITLE, LOG_DIR, LOG_HEADER

try:
    import kakao_notify          # 카카오톡 알림 (없으면 알림 없이 동작)
except Exception as e:
    kakao_notify = None
    print(f"카카오 알림 비활성: {e}")

# 레코더 큐: 경보 이벤트는 ON/OFF 전환과 10초 간격 SNAP뿐이라 실제로는 매우 적다.
# 512는 '디스크가 완전히 멈춘' 비정상 상황에서도 메모리가 무한히 늘지 않게 하는 상한.
_RECORDER_Q = queue.Queue(maxsize=512)
_recorder_thread = None
_recorder_io = {"writer": None, "f": None}   # open_log()가 만든 CSV 핸들 (레코더 스레드만 사용)

# 카카오 전송은 단일 스레드로 직렬화 — 전송 순서 보장 + 동시 전송 폭주 방지
_notify_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kakao-notify")


def open_log():
    LOG_DIR.mkdir(exist_ok=True)
    log_file = LOG_DIR / "log.csv"
    if log_file.exists():
        with open(log_file, encoding="utf-8-sig") as rf:
            header = rf.readline().strip().split(",")
        if header != LOG_HEADER:   # 예전(카메라 1대) 형식이면 따로 보관하고 새로 만든다
            log_file.rename(LOG_DIR / f"log_old_{datetime.now():%Y%m%d_%H%M%S}.csv")
    new_file = not log_file.exists()
    f = open(log_file, "a", newline="", encoding="utf-8-sig")
    writer = csv.writer(f)
    if new_file:
        writer.writerow(LOG_HEADER)
        f.flush()
    return f, writer


def start_recorder(writer, f):
    """레코더 스레드를 시작하고 CSV 핸들을 등록한다 (main에서 open_log 직후 1회 호출)"""
    global _recorder_thread
    _recorder_io["writer"] = writer
    _recorder_io["f"] = f
    if _recorder_thread is None or not _recorder_thread.is_alive():
        _recorder_thread = threading.Thread(target=_recorder_loop, daemon=True,
                                            name="event-recorder")
        _recorder_thread.start()


def save_snapshot(view, alarm, writer, f, reasons=None, when=None):
    """사진을 저장하고 log.csv에 기록한다. 저장에 실패하면 사진 경로 대신 None을 돌려준다.

    reasons/when을 주면 경보의 '현재' 값 대신 이벤트 발생 시점 스냅샷을 사용한다.
    """
    now = datetime.fromtimestamp(when) if when is not None else datetime.now()
    reasons = alarm.reasons if reasons is None else reasons
    # 사진 이름이 겹치면 덮어써져 장부 검증이 실패하므로 밀리초까지 넣는다
    img_path = LOG_DIR / f"{now:%Y%m%d_%H%M%S}_{now.microsecond // 1000:03d}_{alarm.kind}.jpg"
    try:
        # cv2.imwrite는 한글 경로에서 조용히 실패할 수 있어, 인코딩 후 직접 쓴다
        encoded, buf = cv2.imencode(".jpg", view)
        if not encoded:
            raise OSError("JPEG 변환 실패")
        img_path.write_bytes(buf.tobytes())
        print(f"  사진 저장: {img_path}")
    except Exception as e:
        print(f"  사진 저장 실패: {e}")
        img_path = None
    writer.writerow([now.strftime("%Y-%m-%d %H:%M:%S"), alarm.kind, "ON", " / ".join(reasons),
                     img_path.name if img_path else ""])
    f.flush()
    return now, img_path


def notify(text, kind, image_path=None):
    """카카오톡 알림을 단일 워커 스레드에 맡긴다 (네트워크가 느려도 감지는 멈추지 않음)"""
    if kakao_notify is None:
        return
    try:
        _notify_pool.submit(kakao_notify.send_alert, text, kind,
                            str(image_path) if image_path else None)
    except RuntimeError:
        pass   # 종료 후 제출 — 이미 종료 중이므로 무시


def handle_event(alarm, event, view, writer=None, f=None):
    """경보 이벤트를 기록 큐에 넣는다. 호출 스레드(메인 루프)는 파일 I/O를 하지 않는다.

    writer/f를 처음 넘기면 레코더에 등록한다 (start_recorder를 쓰지 않는 호출자와의 호환).
    """
    if writer is not None and f is not None:
        _recorder_io["writer"], _recorder_io["f"] = writer, f
    # 이벤트 시점의 값만 복사해 큐에 넣는다 — 감지 스레드가 alarm.reasons를
    # 다음 프레임에 바꿔도 기록 내용이 달라지지 않게 한다
    item = (alarm, event, view, time.time(),
            list(alarm.reasons) if alarm.reasons else [])
    _RECORDER_Q.put(item)   # 가득 차면 여기서 기다린다 — 이벤트를 버리지 않는다


def _recorder_loop():
    """큐의 이벤트를 순서대로 처리하는 단일 스레드 — CSV/장부 순서 = 이벤트 순서"""
    while True:
        item = _RECORDER_Q.get()
        if item is None:
            return
        alarm, event, view, event_time, reasons = item
        writer, f = _recorder_io["writer"], _recorder_io["f"]
        if writer is None or f is None:
            continue   # start_recorder 전 이벤트 — 버리지 않고 건너뛸 수 없으므로 로깅만
        try:
            _process_event(alarm, event, view, writer, f, event_time, reasons)
        except Exception as e:
            print(f"  [기록 처리 오류] {alarm.kind} {event}: {e}")


def _process_event(alarm, event, view, writer, f, event_time, reasons):
    if event == "ON":
        print(f"[{alarm.kind} 경고 ON] {', '.join(reasons)}")
        t, img = save_snapshot(view, alarm, writer, f, reasons=reasons, when=event_time)
        ledger_hook.record(alarm, "ALARM_ON", " / ".join(reasons), img)
        notify(f"[{ALERT_TITLE[alarm.kind]}]\n{t:%Y-%m-%d %H:%M:%S}\n{' / '.join(reasons)}",
               alarm.kind.lower() + "-" + "-".join(reasons), img)
    elif event == "OFF":
        dur = event_time - alarm.start
        writer.writerow([datetime.fromtimestamp(event_time).strftime("%Y-%m-%d %H:%M:%S"),
                         alarm.kind, "OFF", f"경고 {dur:.0f}초 지속", ""])
        f.flush()
        ledger_hook.record(alarm, "ALARM_OFF", f"경고 {dur:.0f}초 지속")
        print(f"[{alarm.kind} 경고 OFF] 정상 (경고 {dur:.0f}초)")
    elif event == "SNAP":
        _, img = save_snapshot(view, alarm, writer, f, reasons=reasons, when=event_time)
        ledger_hook.record(alarm, "SNAPSHOT", " / ".join(reasons), img)


def shutdown():
    """남은 이벤트를 모두 처리하고 알림 워커를 정리한다. 여러 번 호출해도 안전하다."""
    global _recorder_thread
    if _recorder_thread is not None and _recorder_thread.is_alive():
        _RECORDER_Q.put(None)          # sentinel — 레코더가 큐를 비운 뒤 종료
        _recorder_thread.join()
    try:
        _notify_pool.shutdown(wait=True)
    except Exception:
        pass
