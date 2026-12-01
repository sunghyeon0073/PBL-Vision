"""
카메라 스레드 — 카메라 하나를 읽고, 그 카메라에 붙은 감지기들을 돌린다.
- 카메라 2대: 카메라마다 감지기 1개 (사람 안전 / 공장 안전)
- 카메라 1대: 한 카메라에 감지기 2개 (같은 프레임으로 사람 안전 + 공장 안전을 모두 감지)
최신 화면은 감지기마다 하나씩 views, 경보 이벤트는 공용 큐로 보낸다.
"""
import threading
import time
import traceback

import hud
from hardware import open_camera


class CameraWorker(threading.Thread):
    def __init__(self, camera, detectors, events_q):
        super().__init__(daemon=True)
        self.camera = camera
        self.detectors = detectors
        self.events_q = events_q
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        self.views = self._no_signal()
        self.cap = open_camera(self.camera)

    def _no_signal(self, suffix=""):
        return [hud.no_signal(self.camera, d.title + suffix) for d in self.detectors]

    def get_views(self):
        with self.lock:
            return list(self.views)

    def set_views(self, views):
        with self.lock:
            self.views = views

    def run(self):
        fps, last, fails = 0.0, time.time(), 0
        try:
            while not self.stop_flag.is_set():
                ok, frame = self.cap.read()
                if not ok:
                    fails += 1
                    self.set_views(self._no_signal())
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

                views = []
                for detector in self.detectors:
                    view, events = detector(frame, fps)
                    views.append(view)
                    for alarm, event in events:
                        if event:
                            self.events_q.put((alarm, event, view))
                self.set_views(views)
        except Exception:
            print(f"[CAM {self.camera}] 감지 중 오류로 이 카메라를 멈춥니다:")
            traceback.print_exc()
            self.set_views(self._no_signal(" (ERROR)"))
        finally:
            self.cap.release()
