"""
경보 기록을 위변조 탐지 장부(ledger.py)에 남기고, 그 해시를 카카오톡으로 보낸다.
- events.py 가 record() 를, safety_alarm.py 가 종료할 때 close() 를 부른다.
- 장부 기록이나 전송에 실패해도 감지는 계속된다.
- 해시 전송: 첫 기록은 바로, 그 뒤에는 HASH_SEND_INTERVAL 마다 최대 한 번, 그때의 최신 해시 하나.
  종료할 때 아직 안 보낸 해시가 있으면 보낸다. 장부에는 모든 기록이 저장된다.
  최신 해시는 앞의 기록도 확인해 주지만, 마지막 전송 이후의 기록은 다음 전송까지 보호되지 않는다.
- 장부 검증: python ledger.py verify
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from config import ENV_CAMERA, PPE_CAMERA

try:
    import ledger                # 위변조 탐지 장부 (없으면 장부 없이 동작)
except Exception as e:
    ledger = None
    print(f"장부 기록 비활성: {e}")

try:
    import kakao_notify          # 해시 전송 (없으면 장부 기록만)
except Exception:
    kakao_notify = None          # 안내 메시지는 events.py 가 출력한다

HASH_SEND_INTERVAL = 300         # 해시 카톡을 보내는 최소 간격(초). 전송에 실패해도 이만큼 뒤에 다시 시도

# 장부 기록은 스레드 하나가 순서대로 처리한다 (DB가 잠겨 있어도 화면은 멈추지 않음)
_ledger_worker = ThreadPoolExecutor(max_workers=1)

# 해시 전송은 따로 처리한다 (네트워크가 느려도 장부 기록이 밀리지 않음)
_cond = threading.Condition()    # 아래 값들을 보호하고, 전송 스레드를 깨운다
_latest = None                   # 마지막 기록: (블록 번호, 해시, 설명)
_sent_seq = 0                    # 전송에 성공한 마지막 블록 번호
_closing = False
_sender = None                   # 첫 기록 때 시작하는 전송 스레드


def _has_unsent():
    return _latest is not None and _latest[0] > _sent_seq


def _send_loop():
    global _sent_seq
    next_time = 0.0              # 첫 해시는 바로 보낸다
    while True:
        with _cond:
            _cond.wait_for(lambda: _closing or _has_unsent())
            # 간격이 찰 때까지 기다린다. 종료하면 바로 빠져나온다
            _cond.wait_for(lambda: _closing, timeout=max(0, next_time - time.monotonic()))
            closing = _closing
            item = _latest if _has_unsent() else None
        if item:                 # 보내는 동안에는 잠그지 않는다
            try:
                ok = kakao_notify.send_hash(*item)
            except Exception as e:
                print(f"  [해시 전송 오류] {item[0]}번 블록: {e}")
                ok = False
            if ok:
                with _cond:
                    _sent_seq = item[0]
            next_time = time.monotonic() + HASH_SEND_INTERVAL
        if closing:              # 종료할 때는 한 번만 시도한다
            return


def _queue_hash(seq, digest, label):
    global _latest, _sender
    with _cond:
        _latest = (seq, digest, label)
        if _sender is None:
            # daemon: close() 없이 프로그램이 끝나도 대기 중인 스레드가 종료를 막지 않는다
            _sender = threading.Thread(target=_send_loop, daemon=True)
            _sender.start()
        _cond.notify_all()


def _write(camera, kind, event, detail, image_path):
    try:
        seq, digest = ledger.record_event(camera, kind.lower(), event, detail, image_path)
        print(f"  장부 기록: {seq}:{digest}")
    except Exception as e:
        print(f"  [장부 기록 실패] {kind} {event} {detail}: {e}")
        return
    if kakao_notify is not None:
        _queue_hash(seq, digest, f"{datetime.now():%Y-%m-%d %H:%M:%S} cam{camera} {kind} {event}")


def record(alarm, event, detail, image_path=None):
    """경보 기록 한 건을 장부에 남긴다. event: ALARM_ON / SNAPSHOT / ALARM_OFF"""
    if ledger is None:
        return
    # 카메라 1대 전환 모드에서는 설정과 다른 카메라가 감지할 수 있어, 경보에 적힌 번호를 먼저 쓴다
    camera = getattr(alarm, "camera", None)
    if camera is None:
        camera = PPE_CAMERA if alarm.kind == "PPE" else ENV_CAMERA
    # detail 은 호출하는 쪽에서 지금 값으로 만들어 넘긴다 (alarm.reasons 는 감지 스레드가 바꿀 수 있음)
    _ledger_worker.submit(_write, camera, alarm.kind, event, detail, image_path)


def close():
    """남은 장부 기록을 마치고, 아직 안 보낸 최신 해시를 보낸다 (장부를 먼저 닫아야 최신 해시가 정해진다).
    이미 보내는 중이면 끝날 때까지 기다린 뒤, 남은 최신 해시를 한 번 더 보낼 수 있다."""
    global _closing
    _ledger_worker.shutdown(wait=True)
    with _cond:
        _closing = True
        _cond.notify_all()
    if _sender is not None:
        _sender.join()
        if _has_unsent():
            print("  최신 해시를 보내지 못했습니다. 네트워크 확인 후 'python kakao_notify.py hash' 를 실행하세요.")
