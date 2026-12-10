"""
카메라 스레드 — 카메라 하나를 읽고, 그 카메라에 붙은 감지기들을 돌린다.
- 카메라 2대: 카메라마다 감지기 1개 (사람 안전 / 공장 안전)
- 카메라 1대: 한 카메라에 감지기 2개 (같은 프레임으로 사람 안전 + 공장 안전을 모두 감지)
- 전환 모드: 한 카메라가 빠지면 남은 카메라가 그 감지기를 넘겨받아(adopt), 선택된 감지기 하나만
  돌리고 그 화면만 보여 준다 (switch()). 빠진 카메라가 다시 연결되면 감지기를 돌려준다(give_back).
  빠진 카메라 스레드는 감지기 없이 다시 연결만 시도한다(lent).
최신 화면은 감지기마다 하나씩 views, 경보 이벤트는 공용 큐로 보낸다.
"""
import threading
import time
import traceback

import hud
from hardware import open_camera

LOST_SEC = 1.5         # 이 시간 동안 제대로 된 프레임이 없으면 '연결 끊김'
SLOW_READ_SEC = 0.5    # 프레임 하나 읽는 데 이보다 오래 걸리면 실패로 본다 (정상은 약 0.03초)
REOPEN_SEC = 2.0       # 끊긴 동안 이 간격으로 카메라를 새로 연다
RECONNECT_FRAMES = 10  # 다시 연결된 뒤 이만큼 연속으로 읽혀야 '연결됨' (잠깐 붙었다 떨어지는 것 무시)


def _detector_lock(d):
    """감지기 하나를 두 스레드가 동시에 돌리지 않도록 감지기마다 잠금 하나"""
    if not hasattr(d, "_run_lock"):
        d._run_lock = threading.Lock()
    return d._run_lock


class _Closed:
    """열지 않은 카메라 자리 (카메라가 모두 꽂힐 때까지)"""
    def isOpened(self):
        return False

    def read(self):
        return False, None

    def release(self):
        pass


class CameraWorker(threading.Thread):
    def __init__(self, camera, detectors, events_q):
        super().__init__(daemon=True)
        self.camera = camera
        self.home = list(detectors)   # 원래 이 카메라의 감지기
        self.detectors = list(detectors)
        for d in self.detectors:
            _detector_lock(d)
        self.events_q = events_q
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        self.active = None        # None: 모든 감지기 실행 / 숫자: 그 감지기 하나만 실행 (전환 모드)
        self._want = None         # 다른 스레드(화면 클릭)가 요청한 감지기 번호
        self._ops = []            # 다른 스레드가 요청한 adopt / give_back (이 스레드에서 반영)
        self.lent = False         # True: 감지기를 다른 카메라에 넘겨주고 다시 연결만 시도하는 중
        self.need_index = None    # 다시 열기 전에 이 번호가 열리는지 확인 (카메라가 모두 꽂혀 있는지)
        self.cap = open_camera(self.camera)
        self.connected = self.cap.isOpened()
        self.views_rev = 0          # set_views 호출마다 증가 — 화면 합성 캐시 무효화용
        self._ns_cache = {}         # no_signal 화면 캐시 (연결 끊김 동안 재생성 방지)
        self.views = self._no_signal()

    # ---------- 화면 ----------
    def _running(self):
        if self.lent:
            return []
        return self.detectors if self.active is None else [self.detectors[self.active]]

    def _no_signal(self, suffix=""):
        # 연결 끊김/전환 대기 동안 매 반복 새 배열을 만들지 않도록 캐시.
        # 감지기 목록이 바뀌면(_apply_ops) 캐시를 비운다.
        key = (suffix, self.lent, self.active)
        cached = self._ns_cache.get(key)
        if cached is None:
            cached = [hud.no_signal(self.camera, d.title + suffix) for d in self._running()]
            self._ns_cache[key] = cached
        return cached

    def get_views(self):
        with self.lock:
            return list(self.views)

    def set_views(self, views):
        with self.lock:
            if views is self.views:
                return              # 같은 화면 객체(캐시된 no_signal 등)면 버전도 올리지 않음
            self.views = views
            self.views_rev += 1

    @property
    def switching(self):
        """전환 모드인지 (화면 클릭으로 감지기를 바꿀 수 있는지)"""
        return self.active is not None and not self.lent

    def active_detector(self):
        """전환 모드에서 지금 돌고 있는 감지기 (전환 모드가 아니면 None)"""
        return self.detectors[self.active] if self.switching else None

    # ---------- 다른 스레드(메인)에서 부르는 요청 ----------
    def switch(self):
        """전환 모드에서 다음 감지기로 바꾼다 (화면 클릭 등 다른 스레드에서 호출). 바뀔 감지기의 제목을 반환"""
        with self.lock:
            if self.active is None or len(self.detectors) < 2:
                return None
            cur = self.active if self._want is None else self._want
            self._want = (cur + 1) % len(self.detectors)
            return self.detectors[self._want].title

    def adopt(self, detectors):
        """빠진 카메라의 감지기를 넘겨받아 전환 모드로 (지금 보던 감지기부터 계속 보여 줌)"""
        with self.lock:
            self._ops.append(("adopt", list(detectors)))

    def give_back(self, on_done=None):
        """넘겨받은 감지기를 돌려주고 원래대로 (자기 감지기만 모두 실행). 반영한 뒤 on_done()을 부른다"""
        with self.lock:
            self._ops.append(("give_back", on_done))

    def lend(self, value):
        """감지기를 넘겨준 상태로 표시 / 해제 (넘겨준 동안은 다시 연결만 시도)"""
        if not value:
            for d in self.home:
                d.camera = self.camera   # 화면의 CAM 번호를 원래대로
        self.lent = value
        self.set_views(self._no_signal())

    # ---------- 이 스레드에서 반영 ----------
    def _reset_alarms(self, detectors):
        for d in detectors:
            for alarm in d.alarms:
                if alarm.reset() == "OFF":
                    self.events_q.put((alarm, "OFF", None))

    def _apply_ops(self):
        with self.lock:
            ops, self._ops = self._ops, []
        for op, arg in ops:
            if op == "adopt":
                new = [d for d in arg if d not in self.detectors]
                if not new:
                    continue
                self._reset_alarms(new)      # 빠진 카메라에서 켜져 있던 경보는 끈다
                for d in new:
                    d.camera = self.camera   # 화면의 CAM 번호를 실제 카메라로
                if self.active is None:
                    self.active = 0          # 지금 보던 감지기부터
                self.detectors += new
                self._ns_cache.clear()   # 감지기 구성이 바뀌었으므로 no_signal 캐시 폐기
                print(f"[CAM {self.camera}] 카메라 1대 전환 모드: {self.detectors[self.active].title} 감지 중. "
                      "화면을 클릭하거나 c 키를 누르면 전환됩니다.")
            elif op == "give_back":
                guests = [d for d in self.detectors if d not in self.home]
                if guests:
                    self._reset_alarms(guests)
                    self.detectors = list(self.home)
                    self._ns_cache.clear()
                    with self.lock:
                        self._want = None
                    self.active = None
                    print(f"[CAM {self.camera}] 카메라 2대 모드로 돌아갑니다.")
                if arg:
                    arg()       # 원래 카메라가 감지기를 다시 돌리기 시작 (여기서 다 정리한 뒤에)
            self.set_views(self._no_signal())

    def _apply_switch(self):
        """요청된 전환을 이 스레드에서 반영 — 꺼지는 감지기의 경보는 OFF 처리"""
        with self.lock:
            want, self._want = self._want, None
        if want is None or want == self.active or want >= len(self.detectors):
            return
        self._reset_alarms([self.detectors[self.active]])
        self.active = want
        print(f"[CAM {self.camera}] 화면 전환: {self.detectors[want].title}")
        self.set_views(self._no_signal())

    def _all_plugged(self):
        """Windows는 카메라를 뽑으면 남은 카메라의 번호를 앞으로 당긴다 (1번 → 0번).
        이미 쓰고 있는 카메라도 한 번 더 열리기 때문에, 0번을 다시 열면 다른 카메라를 잡을 수 있다.
        그래서 가장 큰 번호(need_index)가 열릴 때만 = 카메라가 모두 꽂혀 있을 때만 다시 연다."""
        if self.need_index is None or self.need_index == self.camera:
            return True
        probe = open_camera(self.need_index)
        ok = probe.isOpened()
        probe.release()
        return ok

    def _reopen(self):
        """카메라를 새로 연다. 빠진 카메라의 release()가 오래 걸릴 수 있어 옛 연결은 따로 닫는다"""
        old = self.cap
        threading.Thread(target=old.release, daemon=True).start()
        if not self._all_plugged():
            self.cap = _Closed()
            return
        self.cap = open_camera(self.camera)

    def run(self):
        fps, last, goods = 0.0, time.time(), 0
        last_good = last_reopen = time.time()
        try:
            while not self.stop_flag.is_set():
                self._apply_ops()
                if self.active is not None:
                    self._apply_switch()

                t = time.time()
                ok, frame = self.cap.read() if self.cap.isOpened() else (False, None)
                # Windows(DirectShow)에서는 웹캠을 뽑아도 read()가 실패하지 않고 1초씩 기다렸다가
                # 가짜 프레임을 돌려준다. 그래서 '오래 걸린 읽기'도 실패로 본다.
                if ok and time.time() - t > SLOW_READ_SEC:
                    ok = False
                now = time.time()

                if not ok:
                    goods = 0
                    if self.connected and now - last_good > LOST_SEC:
                        self.connected = False
                        print(f"[CAM {self.camera}] 카메라 연결이 끊겼습니다. 다시 연결을 기다립니다.")
                    self.set_views(self._no_signal())
                    # 끊긴 동안은 주기적으로 새로 연다 (다시 꽂으면 옛 연결은 살아나지 않음)
                    if not self.connected and now - last_reopen > REOPEN_SEC:
                        last_reopen = now
                        self._reopen()
                    time.sleep(0.1 if not self.cap.isOpened() else 0.02)
                    continue

                last_good = now
                goods += 1
                if not self.connected and goods >= RECONNECT_FRAMES:
                    self.connected = True
                    print(f"[CAM {self.camera}] 카메라가 다시 연결됐습니다.")

                dt = now - last
                last = now
                fps = 0.9 * fps + 0.1 * (1 / dt) if dt > 0 else fps

                if self.lent or not self.connected:   # 감지기를 넘겨줬거나 아직 안정되기 전이면 연결 확인만
                    continue

                views = []
                for detector in self._running():
                    with detector._run_lock:
                        view, events = detector(frame, fps)
                    views.append(view)
                    for alarm, event in events:
                        if event:
                            if event == "ON":
                                # 장부에 남길 실제 카메라 번호. 카메라가 넘어갈 때는 경보를 먼저
                                # 끄므로(reset), 추가 사진과 OFF 도 이 번호가 맞다
                                alarm.camera = self.camera
                            self.events_q.put((alarm, event, view))
                self.set_views(views)
        except Exception:
            print(f"[CAM {self.camera}] 감지 중 오류로 이 카메라를 멈춥니다:")
            traceback.print_exc()
            self.set_views(self._no_signal(" (ERROR)"))
        finally:
            self.cap.release()


class Failover:
    """카메라 2대 중 하나가 빠지면 남은 카메라로 감지기를 넘기고, 다시 연결되면 돌려준다 (메인 스레드에서 매번 tick())"""

    def __init__(self, workers):
        self.workers = workers if len(workers) == 2 else []
        self.host = None          # 감지기를 모두 맡은 카메라 (전환 모드일 때)
        if self.workers:
            top = max(w.camera for w in self.workers)
            for w in self.workers:
                w.need_index = top

    def tick(self):
        """상태가 바뀌었으면 True (창 크기 조정용)"""
        if not self.workers:
            return False
        a, b = self.workers
        if self.host is None:
            for host, guest in ((a, b), (b, a)):
                if host.connected and not guest.connected and host.is_alive():
                    guest.lend(True)
                    host.adopt(guest.home)
                    self.host = host
                    return True
            return False
        guest = b if self.host is a else a
        if guest.connected and guest.is_alive():
            self.host.give_back(on_done=lambda g=guest: g.lend(False))
            self.host = None
            return True
        return False

    @property
    def switcher(self):
        return self.host if self.host is not None and self.host.switching else None
