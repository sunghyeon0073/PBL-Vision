"""
작업장 안전 감지 (카메라 2대 동시 실행) + 경고등(릴레이) 제어 + 위반 기록 + 카카오 알림
- 1번 카메라 (사람 안전): 안전모 '와' 안전조끼를 둘 다 착용해야 정상.
- 2번 카메라 (공장 안전): 불꽃·연기 감지 + 조도(밝기) 부족 감지.
- 두 카메라는 각자 스레드에서 따로 감지하고, 화면은 한 창에 나란히 보여 준다.
  경보(PPE / FIRE / LIGHT) 중 하나라도 켜지면 경고등을 켜고, 사진·CSV 기록과 카카오 알림을 보낸다.
- 실행: python safety_alarm.py            (사람 안전 = 0번 카메라, 공장 안전 = 1번 카메라)
        python safety_alarm.py 1 0        (카메라 번호를 바꿀 때: [사람 안전] [공장 안전])
  Pi:  cd ~/safety && source venv/bin/activate
       DISPLAY=:0 QT_QPA_PLATFORM=xcb python safety_alarm.py
  (Windows에서는 릴레이 없이 감지 + 기록 + 카카오 알림만 동작)
- 종료: 영상 창에서 q 키, 또는 터미널에서 Ctrl + C  /  f 키: 전체 화면
"""
import csv
import platform
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

import hud

try:
    import kakao_notify          # 카카오톡 알림 (없으면 알림 없이 동작)
except Exception as e:
    kakao_notify = None
    print(f"카카오 알림 비활성: {e}")

try:
    import ncnn  # noqa: F401   NCNN 변환본을 쓸 수 있는지 (Pi에서 빠름)
    HAS_NCNN = True
except ImportError:
    HAS_NCNN = False

BASE_DIR = Path(__file__).resolve().parent   # 모델/기록 경로의 기준 (어디서 실행해도 됨)

# ===== 설정 =====
# 웹캠 번호: 'python safety_alarm.py [사람 안전] [공장 안전]'
_args = [int(a) for a in sys.argv[1:] if a.isdigit()]
PPE_CAMERA = _args[0] if len(_args) > 0 else 0
ENV_CAMERA = _args[1] if len(_args) > 1 else 1
IMGSZ = 640                       # 입력 크기

# --- 사람 안전 (PPE) ---
CONF_TABLE = {                    # 클래스별 최소 확신도 (착용 장비는 조금 낮게 잡아야 놓치지 않음)
    "Person": 0.35,
    "Hardhat": 0.30,
    "Safety Vest": 0.30,
    "NO-Hardhat": 0.45,
    "NO-Safety Vest": 0.45,
}
PPE_ON_FRAMES = 5                 # 연속 몇 프레임 위반이면 경고 ON
PPE_OFF_FRAMES = 15               # 연속 몇 프레임 정상이면 경고 OFF

# --- 공장 안전: 화재/연기 ---
FIRE_CLASSES = {                  # 모델의 클래스 이름(소문자) -> 경고 이유
    "fire": "화재 감지",
    "flame": "화재 감지",
    "smoke": "연기 감지",
}
FIRE_CONF = {"화재 감지": 0.40, "연기 감지": 0.45}  # 이유별 최소 확신도
FIRE_ON_FRAMES = 3                # 화재는 위험하니 더 빨리 경고
FIRE_OFF_FRAMES = 30              # 불이 꺼진 뒤 충분히 확인하고 경고 해제
FIRE_EVERY = 1                    # 화재 모델을 몇 프레임마다 돌릴지 (느리면 2~3으로)

# --- 공장 안전: 조도 ---
DARK_LEVEL = 60                   # 화면 평균 밝기(0~255)가 이보다 낮으면 '조도 부족'
LIGHT_ON_FRAMES = 30              # 잠깐 가려지는 건 무시 (약 1~3초)
LIGHT_OFF_FRAMES = 30

# --- 경고등 릴레이 ---
RELAY_PINS = {"PPE": 17, "FIRE": 17, "LIGHT": 17}   # 경보별 GPIO 번호 (같은 경고등이면 모두 17)
RELAY_ON_HIGH = True              # 'pinctrl set 17 op dh'에서 켜졌으면 True

LOG_DIR = BASE_DIR / "violations" # 위반 사진/기록 저장 폴더
SNAPSHOT_INTERVAL = 10            # 경고가 계속될 때 몇 초마다 사진을 추가로 저장할지
VIEW_HEIGHT = 480                 # 두 화면을 나란히 붙일 때의 높이
# =================

HAS_RELAY = shutil.which("pinctrl") is not None   # Pi에만 있음. 노트북에서는 릴레이 없이 동작
LOG_HEADER = ["시간", "종류", "상태", "이유", "사진"]
ALERT_TITLE = {"PPE": "안전 경고", "FIRE": "화재 경고", "LIGHT": "조도 경고"}


def find_model(stem):
    """stem_ncnn_model(NCNN 사용 가능할 때) 또는 stem.pt 를 찾는다. 루트 → Su/SafeWatch-main 순서"""
    names = ([f"{stem}_ncnn_model"] if HAS_NCNN else []) + [f"{stem}.pt"]
    for d in (BASE_DIR, BASE_DIR / "Su" / "SafeWatch-main"):
        for n in names:
            if (d / n).exists():
                return d / n
    return None


def set_relay(pin, on):
    if not HAS_RELAY:
        return
    level = "dh" if (on == RELAY_ON_HIGH) else "dl"
    subprocess.run(["pinctrl", "set", str(pin), "op", level], check=False)


def open_camera(index):
    if platform.system() == "Windows":
        return cv2.VideoCapture(index, cv2.CAP_DSHOW)   # Windows에서 카메라가 빨리 열림
    return cv2.VideoCapture(index)


class Alarm:
    """연속 프레임 수로 경고 ON/OFF를 판단하는 경보 하나"""

    def __init__(self, kind, on_frames, off_frames):
        self.kind = kind
        self.on_frames = on_frames
        self.off_frames = off_frames
        self.on = False
        self.bad = self.good = 0
        self.start = self.last_snap = 0.0
        self.reasons = []
        self.events = 0

    @property
    def progress(self):
        return 0 if self.on else min(self.bad / self.on_frames, 1)

    @property
    def seconds(self):
        return time.time() - self.start if self.on else 0

    def update(self, violation, reasons):
        """이번 프레임 결과를 반영하고 'ON' / 'OFF' / 'SNAP' / None 중 하나를 반환"""
        if violation:
            self.bad += 1
            self.good = 0
            self.reasons = reasons
        else:
            self.good += 1
            self.bad = 0

        now = time.time()
        if not self.on and self.bad >= self.on_frames:
            self.on = True
            self.start = self.last_snap = now
            self.events += 1
            return "ON"
        if self.on and self.good >= self.off_frames:
            self.on = False
            return "OFF"
        if self.on and now - self.last_snap >= SNAPSHOT_INTERVAL:
            self.last_snap = now
            return "SNAP"
        return None


# ---------- 1번 카메라: 사람 안전 ----------
def center_in(box, area):
    """box의 중심점이 area 안에 있는지"""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return area[0] <= cx <= area[2] and area[1] <= cy <= area[3]


def check_violation(dets):
    """
    dets: [(클래스명, [x1,y1,x2,y2]), ...]
    반환: (위반 여부, 이유 리스트)
    """
    persons = [b for n, b in dets if n == "Person"]
    helmets = [b for n, b in dets if n == "Hardhat"]
    vests = [b for n, b in dets if n == "Safety Vest"]
    names = {n for n, _ in dets}
    reasons = []

    # 1) 미착용이 직접 감지되면 바로 위반
    if "NO-Hardhat" in names:
        reasons.append("안전모 미착용")
    if "NO-Safety Vest" in names:
        reasons.append("안전조끼 미착용")

    # 2) 사람마다 안전모와 조끼가 둘 다 있는지 확인
    for p in persons:
        h = p[3] - p[1]
        upper = [p[0], p[1] - h * 0.15, p[2], p[1] + h * 0.45]   # 머리 쪽 영역
        if not any(center_in(b, upper) for b in helmets):
            reasons.append("안전모 미착용")
        if not any(center_in(b, p) for b in vests):
            reasons.append("안전조끼 미착용")

    # 3) 사람 박스는 못 찾았지만 장비 일부만 보이는 경우
    if not persons and names & {"Hardhat", "Safety Vest"}:
        if not helmets:
            reasons.append("안전모 미착용")
        if not vests:
            reasons.append("안전조끼 미착용")

    reasons = sorted(set(reasons))
    return bool(reasons), reasons


class PPEDetector:
    title = "PPE MONITOR"

    def __init__(self, model_path, camera):
        self.model = YOLO(str(model_path))
        self.ids = [i for i, n in self.model.names.items() if n in CONF_TABLE]
        if not self.ids:
            raise ValueError(f"PPE 모델 클래스 {list(self.model.names.values())} 중 CONF_TABLE과 맞는 이름이 없습니다.")
        self.min_conf = min(CONF_TABLE.values())
        self.camera = camera
        self.alarm = Alarm("PPE", PPE_ON_FRAMES, PPE_OFF_FRAMES)
        self.alarms = [self.alarm]

    def __call__(self, frame, fps):
        t0 = time.time()
        result = self.model.predict(frame, imgsz=IMGSZ, conf=self.min_conf,
                                    classes=self.ids, verbose=False)[0]
        ms = (time.time() - t0) * 1000

        dets, boxes = [], []
        for c, cf, xyxy in zip(result.boxes.cls, result.boxes.conf, result.boxes.xyxy):
            n = self.model.names[int(c)]
            if float(cf) >= CONF_TABLE[n]:
                dets.append((n, xyxy.tolist()))
                boxes.append((n, float(cf), xyxy.tolist()))

        violation, now_reasons = check_violation(dets)
        event = self.alarm.update(violation, now_reasons)

        a = self.alarm
        present = bool(dets)
        view = hud.draw(frame, boxes, {
            "title": self.title,
            "alarm": a.on,
            "reasons": a.reasons if a.on else now_reasons,
            "progress": a.progress,
            "fps": fps, "ms": ms, "camera": self.camera, "events": a.events,
            "alarm_sec": a.seconds,
            "persons": sum(1 for d in dets if d[0] == "Person"),
            "helmet": None if not present else not any("안전모" in r for r in now_reasons),
            "vest": None if not present else not any("조끼" in r for r in now_reasons),
        })
        return view, [(a, event)]


# ---------- 2번 카메라: 공장 안전 (화재·연기 + 조도) ----------
class EnvDetector:
    title = "FIRE · LIGHT MONITOR"

    def __init__(self, model_path, camera):
        self.model = None
        if model_path is None:
            print("화재 모델(fire_n.pt)이 없어 화재 감지를 건너뜁니다. 조도 감지만 동작합니다.")
        else:
            self.model = YOLO(str(model_path))
            self.ids = [i for i, n in self.model.names.items() if n.lower() in FIRE_CLASSES]
            if not self.ids:
                print(f"화재 모델 클래스 {list(self.model.names.values())} 중 FIRE_CLASSES와 맞는 이름이 없어 화재 감지를 건너뜁니다.")
                self.model = None
            self.min_conf = min(FIRE_CONF.values())
        self.camera = camera
        self.fire = Alarm("FIRE", FIRE_ON_FRAMES, FIRE_OFF_FRAMES)
        self.light = Alarm("LIGHT", LIGHT_ON_FRAMES, LIGHT_OFF_FRAMES)
        self.alarms = [self.fire, self.light]
        self.frame_no = 0
        self.boxes = []          # 화재 모델을 건너뛴 프레임에도 직전 박스를 그리기 위해 보관
        self.ms = 0.0
        self.brightness = None

    def detect_fire(self, frame):
        t0 = time.time()
        result = self.model.predict(frame, imgsz=IMGSZ, conf=self.min_conf,
                                    classes=self.ids, verbose=False)[0]
        self.ms = (time.time() - t0) * 1000
        boxes, reasons = [], set()
        for c, cf, xyxy in zip(result.boxes.cls, result.boxes.conf, result.boxes.xyxy):
            name = self.model.names[int(c)].lower()
            reason = FIRE_CLASSES[name]
            if float(cf) >= FIRE_CONF[reason]:
                boxes.append((name, float(cf), xyxy.tolist()))
                reasons.add(reason)
        self.boxes = boxes
        reasons = sorted(reasons)
        return bool(reasons), reasons

    def __call__(self, frame, fps):
        self.frame_no += 1
        events = []

        if self.model is not None and self.frame_no % FIRE_EVERY == 0:
            events.append((self.fire, self.fire.update(*self.detect_fire(frame))))

        # 조도: 흑백 평균 밝기 (작게 줄여서 계산, 흔들림 줄이려고 평균을 부드럽게)
        gray = cv2.cvtColor(cv2.resize(frame, (160, 120)), cv2.COLOR_BGR2GRAY)
        b = float(np.mean(gray))
        self.brightness = b if self.brightness is None else 0.8 * self.brightness + 0.2 * b
        dark = self.brightness < DARK_LEVEL
        events.append((self.light, self.light.update(dark, ["조도 부족"] if dark else [])))

        on = [a for a in self.alarms if a.on]
        reasons = [r for a in on for r in a.reasons]
        view = hud.draw_env(frame, self.boxes, {
            "alarm": bool(on),
            "reasons": reasons,
            "progress": max(self.fire.progress, self.light.progress),
            "checking": "fire" if self.fire.progress >= self.light.progress else "light",
            "fps": fps, "ms": self.ms, "camera": self.camera,
            "events": self.fire.events + self.light.events,
            "alarm_sec": max((a.seconds for a in on), default=0),
            "brightness": self.brightness, "dark_level": DARK_LEVEL,
            "fire_enabled": self.model is not None,
        })
        return view, events


# ---------- 카메라 스레드 ----------
class CameraWorker(threading.Thread):
    """카메라 하나를 읽고 감지하는 스레드. 최신 화면은 self.view, 경보 이벤트는 공용 큐로 보낸다."""

    def __init__(self, detector, events_q):
        super().__init__(daemon=True)
        self.detector = detector
        self.camera = detector.camera
        self.events_q = events_q
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        self.view = hud.no_signal(self.camera, detector.title)
        self.cap = open_camera(self.camera)

    def get_view(self):
        with self.lock:
            return self.view

    def set_view(self, view):
        with self.lock:
            self.view = view

    def run(self):
        fps, last, fails = 0.0, time.time(), 0
        try:
            while not self.stop_flag.is_set():
                ok, frame = self.cap.read()
                if not ok:
                    fails += 1
                    self.set_view(hud.no_signal(self.camera, self.detector.title))
                    if fails % 30 == 0:   # 계속 실패하면 카메라를 다시 연다 (USB 접촉 불량 등)
                        print(f"[CAM {self.camera}] 프레임을 읽지 못해 카메라를 다시 엽니다.")
                        self.cap.release()
                        self.cap = open_camera(self.camera)
                    time.sleep(0.1)
                    continue
                fails = 0

                dt = time.time() - last
                last = time.time()
                fps = 0.9 * fps + 0.1 * (1 / dt) if dt > 0 else fps

                view, events = self.detector(frame, fps)
                self.set_view(view)
                for alarm, event in events:
                    if event:
                        self.events_q.put((alarm, event, view))
        except Exception:
            print(f"[CAM {self.camera}] 감지 중 오류로 이 카메라를 멈춥니다:")
            traceback.print_exc()
            self.set_view(hud.no_signal(self.camera, self.detector.title + " (ERROR)"))
        finally:
            self.cap.release()


# ---------- 기록 / 알림 ----------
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
    now = datetime.now()
    img_path = LOG_DIR / f"{now:%Y%m%d_%H%M%S}_{alarm.kind}.jpg"
    cv2.imwrite(str(img_path), view)
    writer.writerow([now.strftime("%Y-%m-%d %H:%M:%S"), alarm.kind, "ON", " / ".join(alarm.reasons), img_path.name])
    f.flush()
    print(f"  사진 저장: {img_path}")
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
        notify(f"[{ALERT_TITLE[alarm.kind]}]\n{t:%Y-%m-%d %H:%M:%S}\n{' / '.join(alarm.reasons)}",
               alarm.kind.lower() + "-" + "-".join(alarm.reasons), img)
    elif event == "OFF":
        dur = time.time() - alarm.start
        writer.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), alarm.kind, "OFF", f"경고 {dur:.0f}초 지속", ""])
        f.flush()
        print(f"[{alarm.kind} 경고 OFF] 정상 (경고 {dur:.0f}초)")
    elif event == "SNAP":
        save_snapshot(view, alarm, writer, f)


def side_by_side(views):
    """화면들을 같은 높이로 맞춰 가로로 붙인다"""
    out = []
    for v in views:
        h, w = v.shape[:2]
        out.append(v if h == VIEW_HEIGHT else cv2.resize(v, (int(w * VIEW_HEIGHT / h), VIEW_HEIGHT)))
    return cv2.hconcat(out)


def main():
    if PPE_CAMERA == ENV_CAMERA:
        print(f"두 카메라 번호가 같습니다({PPE_CAMERA}). 'python safety_alarm.py 0 1'처럼 서로 다르게 지정하세요.")
        return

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

    events_q = queue.Queue()
    workers = []
    for d in detectors:
        w = CameraWorker(d, events_q)
        if not w.cap.isOpened():
            print(f"[CAM {d.camera}] 웹캠을 열 수 없습니다. 연결과 번호를 확인하세요. (이 카메라는 다시 연결을 시도합니다)")
        workers.append(w)

    alarms = [a for d in detectors for a in d.alarms]
    pins = sorted(set(RELAY_PINS[a.kind] for a in alarms))
    relay_state = {}
    for pin in pins:
        set_relay(pin, False)
        relay_state[pin] = False

    f, writer = open_log()
    WINDOW = "AI Safety Monitor"
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
    cv2.resizeWindow(WINDOW, 640 * len(workers), VIEW_HEIGHT)
    full = False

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

            cv2.imshow(WINDOW, side_by_side([w.get_view() for w in workers]))
            key = cv2.waitKey(15) & 0xFF
            if key == ord("q"):
                break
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
        for pin in pins:
            set_relay(pin, False)   # 종료할 때 경고등은 반드시 끄기
        cv2.destroyAllWindows()
        f.close()
        print("종료했습니다. 경고등 OFF")


if __name__ == "__main__":
    main()
