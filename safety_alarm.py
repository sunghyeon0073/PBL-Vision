"""
작업장 안전 감지 (카메라 2대 동시 실행) + 경고등(릴레이) 제어 + 위반 기록 + 카카오 알림
- 1번 카메라 (사람 안전): 안전모 '와' 안전조끼를 둘 다 착용해야 정상.
- 2번 카메라 (공장 안전): 불꽃·연기 감지 + 조도(밝기) 부족 감지.
- 두 카메라는 각자 스레드에서 따로 감지하고, 화면은 한 창에 나란히 보여 준다.
  경보(PPE / FIRE / LIGHT) 중 하나라도 켜지면 경고등을 켜고, 사진·CSV 기록과 카카오 알림을 보낸다.
- 실행: python safety_alarm.py            (사람 안전 = 0번 카메라, 공장 안전 = 1번 카메라)
        python safety_alarm.py 1 0        (카메라 번호를 바꿀 때: [사람 안전] [공장 안전])
        python safety_alarm.py 0 0        (카메라 1대 모드: 한 카메라로 두 가지를 모두 감지)
        카메라 2대 중 하나가 연결돼 있지 않거나 실행 중에 빠지면 자동으로 '전환 모드':
        남은 카메라가 두 감지를 맡고, 화면 클릭(또는 c 키)으로 사람 안전 / 공장 안전 화면을 실시간 전환.
        빠진 카메라를 다시 꽂으면 카메라 2대 모드로 자동 복귀
  Pi:  cd ~/PBL-Vision && source venv/bin/activate
       DISPLAY=:0 QT_QPA_PLATFORM=xcb python safety_alarm.py 0 0   (웹캠 1대)
  (Windows에서는 릴레이 없이 감지 + 기록 + 카카오 알림만 동작)
- 파일 구성 (기능별로 나눔 — 자기 담당 파일만 고치면 충돌이 줄어든다)
    config.py          설정값 (카메라 번호, 확신도, 프레임 수, 핀 번호 ...)
    detectors/ppe.py   사람 안전: 안전모·조끼 판단
    detectors/fire.py  화재·연기 감지
    detectors/light.py 조도 감지
    detectors/env.py   2번 카메라 화면 (fire + light 묶음)
    alarm.py           경보 ON/OFF 판단 (공통)
    camera_worker.py   카메라 스레드 (공통)
    events.py          사진·CSV 기록 + 카카오 알림
    hardware.py        웹캠 열기, 릴레이, 모델 파일 찾기
    hud.py             화면 디자인
- 종료: 영상 창에서 q 키, 또는 터미널에서 Ctrl + C  /  f 키: 전체 화면  /  c 키·클릭: 화면 전환(전환 모드)
"""
import queue

import cv2

import hud
import ledger_hook
from camera_worker import CameraWorker, Failover
from config import BASE_DIR, ENV_CAMERA, PPE_CAMERA, RELAY_PINS, VIEW_HEIGHT
from detectors import EnvDetector, PPEDetector
from events import handle_event, open_log
import events as events_mod
from hardware import apply_cpu_settings, find_model, set_relay


def side_by_side(views):
    """화면들을 같은 높이로 맞춰 가로로 붙인다"""
    out = []
    for v in views:
        h, w = v.shape[:2]
        out.append(v if h == VIEW_HEIGHT else cv2.resize(v, (int(w * VIEW_HEIGHT / h), VIEW_HEIGHT)))
    return cv2.hconcat(out)


def main():
    apply_cpu_settings()   # PBL_TORCH_THREADS 등 환경변수 — 미설정 시 기본값 유지
    single = PPE_CAMERA == ENV_CAMERA   # 카메라 1대 모드: 같은 프레임으로 두 가지를 모두 감지
    if single:
        print(f"[CAM {PPE_CAMERA}] 카메라 1대 모드: 사람 안전 + 공장 안전을 한 카메라로 감지합니다.")

    detectors = []
    ppe_path = find_model("ppe_n")
    if ppe_path is None:
        print("PPE 모델(ppe_n.pt)이 없어 사람 안전 감지를 건너뜁니다.")
    else:
        print(f"[CAM {PPE_CAMERA}] 사람 안전: {ppe_path.relative_to(BASE_DIR)}")
        detectors.append(PPEDetector(ppe_path, PPE_CAMERA))
    fire_path = find_model("fire_n")
    print(f"[CAM {ENV_CAMERA}] 공장 안전: {fire_path.relative_to(BASE_DIR) if fire_path else '조도만'}")
    detectors.append(EnvDetector(fire_path, ENV_CAMERA))

    # 카메라 번호별로 감지기를 묶어서, 카메라마다 스레드 하나
    by_camera = {}
    for d in detectors:
        by_camera.setdefault(d.camera, []).append(d)

    events_q = queue.Queue()
    workers = []
    for camera, ds in by_camera.items():
        w = CameraWorker(camera, ds, events_q)
        if not w.cap.isOpened():
            print(f"[CAM {camera}] 웹캠을 열 수 없습니다. 연결과 번호를 확인하세요. (이 카메라는 다시 연결을 시도합니다)")
        workers.append(w)

    # 전환 모드: 실행 중이든 시작할 때든 카메라 1대가 빠지면, 남은 카메라가 두 감지를 넘겨받아
    # 화면 클릭(또는 c 키)으로 바꿔 가며 감지한다. 빠진 카메라가 다시 연결되면 카메라 2대 모드로 돌아간다.
    failover = Failover(workers)

    alarms = [a for d in detectors for a in d.alarms]
    pins = sorted(set(RELAY_PINS[a.kind] for a in alarms))
    relay_state = {}
    for pin in pins:
        set_relay(pin, False)
        relay_state[pin] = False

    f, writer = open_log()
    events_mod.start_recorder(writer, f)   # JPEG/CSV 기록은 별도 스레드 — 메인 루프 블로킹 방지
    WINDOW = "AI Safety Monitor"
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
    full = False
    n_views = None   # 화면 개수가 바뀌면 창 크기를 다시 맞춘다
    no_cam_view = hud.no_signal(PPE_CAMERA, "NO CAMERA")
    screen_cache = {"key": None, "img": None}   # 변화가 없으면 합성 결과 재사용

    def on_mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN and failover.switcher:
            failover.switcher.switch()
    cv2.setMouseCallback(WINDOW, on_mouse)

    for w in workers:
        w.start()

    try:
        while True:
            # 경보 이벤트 처리 (기록·알림은 이 스레드에서만)
            while True:
                try:
                    alarm, event, view = events_q.get_nowait()
                except queue.Empty:
                    break
                handle_event(alarm, event, view, writer, f)

            # 같은 핀을 쓰는 경보 중 하나라도 켜져 있으면 릴레이 ON (바뀔 때만 명령)
            for pin in pins:
                want = any(a.on for a in alarms if RELAY_PINS[a.kind] == pin)
                if want != relay_state[pin]:
                    set_relay(pin, want)
                    relay_state[pin] = want

            failover.tick()   # 카메라가 빠지거나 다시 연결되면 감지기를 넘기고 돌려준다
            switcher = failover.switcher
            views = [v for w in workers for v in w.get_views()]
            if not views:
                views = [no_cam_view]
            if len(views) != n_views and not full:
                n_views = len(views)
                cv2.resizeWindow(WINDOW, 640 * n_views, VIEW_HEIGHT)
            # 화면 합성 캐시: 모든 워커의 뷰 버전과 전환 상태가 같으면 이전 결과 재사용.
            # (연결 끊김·전환 대기 등 화면이 그대로인 동안 resize+hconcat+힌트 렌더링 생략)
            comp_key = (tuple((id(w), w.views_rev) for w in workers),
                        id(switcher), switcher.active if switcher else None,
                        isinstance(switcher.active_detector(), PPEDetector) if switcher else False)
            if comp_key != screen_cache["key"]:
                screen = side_by_side(views)
                if switcher:
                    if isinstance(switcher.active_detector(), PPEDetector):
                        screen = hud.switch_hint(screen, "클릭: 화재·연기 감지로 전환", "CLICK: FIRE MONITOR")
                    else:
                        screen = hud.switch_hint(screen, "클릭: 안전장비 감지로 전환", "CLICK: PPE MONITOR")
                screen_cache["key"] = comp_key
                screen_cache["img"] = screen
            cv2.imshow(WINDOW, screen_cache["img"])
            key = cv2.waitKey(15) & 0xFF
            if key == ord("q"):
                break
            if key == ord("c") and switcher:   # 전환 모드: 클릭 대신 키보드로 화면 전환
                switcher.switch()
            if key == ord("f"):   # 전체 화면 켜기/끄기
                full = not full
                cv2.setWindowProperty(WINDOW, cv2.WND_PROP_FULLSCREEN,
                                      cv2.WINDOW_FULLSCREEN if full else cv2.WINDOW_NORMAL)
    except KeyboardInterrupt:
        pass
    finally:
        for w in workers:
            w.stop_flag.set()
        for w in workers:
            w.join(timeout=3)
        # 워커 종료 후 남은 경보 이벤트를 먼저 기록 큐에 넣고, 레코더가 다 처리할 때까지 기다린다
        while True:
            try:
                alarm, event, view = events_q.get_nowait()
            except queue.Empty:
                break
            handle_event(alarm, event, view, writer, f)
        events_mod.shutdown()       # 대기 중인 스냅샷/CSV/알림을 모두 처리
        for pin in pins:
            set_relay(pin, False)   # 종료할 때 경고등은 반드시 끄기
        cv2.destroyAllWindows()
        f.close()
        ledger_hook.close()   # 남은 장부 기록과 해시 전송을 마저 처리
        print("종료했습니다. 경고등 OFF")


if __name__ == "__main__":
    main()
