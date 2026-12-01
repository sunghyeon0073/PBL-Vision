"""
경보 기록을 위변조 탐지 장부(ledger.py)에 남기고, 그 해시를 카카오톡으로 보낸다.
- events.py 가 record() 를, safety_alarm.py 가 종료할 때 close() 를 부른다.
- 장부 기록이나 전송에 실패해도 감지는 계속된다.
- 장부 검증: python ledger.py verify
"""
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

# 이 이벤트를 기록하면 해시를 카톡으로 보낸다 (SNAPSHOT은 다음 해시가 함께 보호)
HASH_SEND_EVENTS = ("ALARM_ON", "ALARM_OFF")

# 장부 기록은 스레드 하나가 순서대로 처리한다 (DB가 잠겨 있어도 화면은 멈추지 않음)
_ledger_worker = ThreadPoolExecutor(max_workers=1)
# 해시 전송은 따로 처리한다 (네트워크가 느려도 장부 기록이 밀리지 않음)
_hash_sender = ThreadPoolExecutor(max_workers=1)
# 아래 두 값은 장부 스레드만 바꾼다 (close()는 장부 스레드가 끝난 뒤에 읽는다)
_pending_sends = []              # 아직 끝나지 않았을 수 있는 전송들
_latest = None                   # 마지막으로 기록한 (블록 번호, 해시)


def _write(camera, kind, event, detail, image_path):
    global _latest
    try:
        seq, digest = ledger.record_event(camera, kind.lower(), event, detail, image_path)
        _latest = (seq, digest)
        print(f"  장부 기록: {seq}:{digest}")
    except Exception as e:
        print(f"  [장부 기록 실패] {kind} {event} {detail}: {e}")
        return
    if kakao_notify is not None and event in HASH_SEND_EVENTS:
        label = f"{datetime.now():%Y-%m-%d %H:%M:%S} cam{camera} {kind} {event}"
        _pending_sends[:] = [s for s in _pending_sends if not s.done()]
        _pending_sends.append(_hash_sender.submit(kakao_notify.send_hash, seq, digest, label))


def record(alarm, event, detail, image_path=None):
    """경보 기록 한 건을 장부에 남긴다. event: ALARM_ON / SNAPSHOT / ALARM_OFF"""
    if ledger is None:
        return
    camera = PPE_CAMERA if alarm.kind == "PPE" else ENV_CAMERA
    # detail 은 호출하는 쪽에서 지금 값으로 만들어 넘긴다 (alarm.reasons 는 감지 스레드가 바꿀 수 있음)
    _ledger_worker.submit(_write, camera, alarm.kind, event, detail, image_path)


def close():
    """남은 장부 기록을 마치고 해시 전송을 정리한다 (해시 전송은 장부 기록이 만들므로 장부를 먼저 닫는다).
    밀린 전송은 취소하고 최신 해시 하나만 보낸다. 최신 해시가 앞의 기록도 보호하므로
    네트워크가 느려도 종료가 밀린 건수만큼 늦어지지 않는다. 이미 보내는 중인 것은 끝날 때까지 기다린다."""
    _ledger_worker.shutdown(wait=True)
    # cancel()은 아직 시작하지 않은 전송만 취소하고 True를 돌려준다
    cancelled = sum(s.cancel() for s in _pending_sends)
    if cancelled:
        print(f"  밀린 해시 전송 {cancelled}건 대신 최신 해시를 보냅니다.")
        _hash_sender.submit(kakao_notify.send_hash, *_latest, f"{datetime.now():%Y-%m-%d %H:%M:%S} 종료 전 최신")
    _hash_sender.shutdown(wait=True)
