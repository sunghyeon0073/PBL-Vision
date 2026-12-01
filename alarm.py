"""경보 하나 — 연속 프레임 수로 경고 ON/OFF를 판단한다 (모든 감지 기능이 같이 쓰는 공통 부품)"""
import time

from config import SNAPSHOT_INTERVAL


class Alarm:
    def __init__(self, kind, on_frames, off_frames):
        self.kind = kind              # "PPE" / "FIRE" / "LIGHT"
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

    def reset(self):
        """감지를 멈출 때 상태를 비운다. 켜져 있었으면 'OFF'를 반환 (경고등이 켜진 채 남지 않게)"""
        was_on = self.on
        self.on = False
        self.bad = self.good = 0
        return "OFF" if was_on else None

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
