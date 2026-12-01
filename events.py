"""기록 / 알림 — 경보 이벤트가 오면 사진·CSV를 남기고 카카오톡을 보낸다"""
import csv
import threading
import time
from datetime import datetime

import cv2

import ledger_hook
from config import ALERT_TITLE, LOG_DIR, LOG_HEADER

try:
    import kakao_notify          # 카카오톡 알림 (없으면 알림 없이 동작)
except Exception as e:
    kakao_notify = None
    print(f"카카오 알림 비활성: {e}")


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


def save_snapshot(view, alarm, writer, f):
    """사진을 저장하고 log.csv에 기록한다. 저장에 실패하면 사진 경로 대신 None을 돌려준다."""
    now = datetime.now()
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
    writer.writerow([now.strftime("%Y-%m-%d %H:%M:%S"), alarm.kind, "ON", " / ".join(alarm.reasons),
                     img_path.name if img_path else ""])
    f.flush()
    return now, img_path


def notify(text, kind, image_path=None):
    """카카오톡 알림을 별도 스레드로 보낸다 (네트워크가 느려도 감지는 멈추지 않음)"""
    if kakao_notify is None:
        return
    threading.Thread(target=kakao_notify.send_alert, args=(text, kind, str(image_path) if image_path else None),
                     daemon=True).start()


def handle_event(alarm, event, view, writer, f):
    if event == "ON":
        print(f"[{alarm.kind} 경고 ON] {', '.join(alarm.reasons)}")
        t, img = save_snapshot(view, alarm, writer, f)
        ledger_hook.record(alarm, "ALARM_ON", " / ".join(alarm.reasons), img)
        notify(f"[{ALERT_TITLE[alarm.kind]}]\n{t:%Y-%m-%d %H:%M:%S}\n{' / '.join(alarm.reasons)}",
               alarm.kind.lower() + "-" + "-".join(alarm.reasons), img)
    elif event == "OFF":
        dur = time.time() - alarm.start
        writer.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), alarm.kind, "OFF", f"경고 {dur:.0f}초 지속", ""])
        f.flush()
        ledger_hook.record(alarm, "ALARM_OFF", f"경고 {dur:.0f}초 지속")
        print(f"[{alarm.kind} 경고 OFF] 정상 (경고 {dur:.0f}초)")
    elif event == "SNAP":
        _, img = save_snapshot(view, alarm, writer, f)
        ledger_hook.record(alarm, "SNAPSHOT", " / ".join(alarm.reasons), img)
