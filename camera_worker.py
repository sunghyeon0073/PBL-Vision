"""
카메라 스레드 — 카메라 하나를 읽고, 그 카메라에 붙은 감지기들을 돌린다.
- 카메라 2대: 카메라마다 감지기 1개 (사람 안전 / 공장 안전)
- 카메라 1대: 한 카메라에 감지기 2개 (같은 프레임으로 사람 안전 + 공장 안전을 모두 감지)
- 전환 모드: 한 카메라에 감지기 2개를 붙이되, 선택된 감지기 하나만 돌리고 그 화면만 보여 준다 (switch())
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
        self.active = None        # None: 모든 감지기 실행 / 숫자: 그 감지기 하나만 실행 (전환 모드)
        self._want = None         # 다른 스레드(화면 클릭)가 요청한 감지기 번호
        self.views = self._no_signal()
        self.cap = open_camera(self.camera)

    def _running(self):
        return self.detectors if self.active is None else [self.detectors[self.active]]

    def _no_signal(self, suffix=""):
        return [hud.no_signal(self.camera, d.title + suffix) for d in self._running()]

    def get_views(self):
        with self.lock:
            return list(self.views)

    def set_views(self, views):
        with self.lock:
            self.views = views

    def switch(self):
        """전환 모드에서 다음 감지기로 바꾼다 (화면 클릭 등 다른 스레드에서 호출). 바뀔 감지기의 제목을 반환"""
        with self.lock:
            cur = self.active if self._want is None else self._want
            self._want = (cur + 1) % len(self.detectors)
            return self.detectors[self._want].title

    def _apply_switch(self):
        """요청된 전환을 이 스레드에서 반영 — 꺼지는 감지기의 경보는 OFF 처리"""
        with self.lock:
            want, self._want = self._want, None
        if want is None or want == self.active:
            return
        for alarm in self.detectors[self.active].alarms:
            if alarm.reset() == "OFF":
                self.events_q.put((alarm, "OFF", None))
        self.active = want
        print(f"[CAM {self.camera}] 화면 전환: {self.detectors[want].title}")
        self.set_views(self._no_signal())

    def run(self):
        fps, last, fails = 0.0, time.time(), 0
        try:
            while not self.stop_flag.is_set():
                if self.active is not None:
                    self._apply_switch()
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
                for detector in self._running():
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
