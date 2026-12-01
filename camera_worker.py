"""카메라 스레드 — 카메라 하나를 읽고 감지기를 돌린다. 최신 화면은 view, 경보 이벤트는 공용 큐로 보낸다."""
import threading
import time
import traceback

import hud
from hardware import open_camera


class CameraWorker(threading.Thread):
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
