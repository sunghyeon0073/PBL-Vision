"""2번 카메라: 공장 안전 — 화재·연기(fire.py) + 조도(light.py)를 묶어 한 화면으로 보여 준다"""
import hud
from alarm import Alarm
from config import DARK_LEVEL, FIRE_EVERY, FIRE_OFF_FRAMES, FIRE_ON_FRAMES, LIGHT_OFF_FRAMES, LIGHT_ON_FRAMES
from detectors.fire import FireModel
from detectors.light import LightMeter


class EnvDetector:
    title = "FIRE · LIGHT MONITOR"

    def __init__(self, model_path, camera):
        self.camera = camera
        self.fire_model = FireModel(model_path)
        self.light_meter = LightMeter()
        self.fire = Alarm("FIRE", FIRE_ON_FRAMES, FIRE_OFF_FRAMES)
        self.light = Alarm("LIGHT", LIGHT_ON_FRAMES, LIGHT_OFF_FRAMES)
        self.alarms = [self.fire, self.light]
        self.frame_no = 0

    def __call__(self, frame, fps):
        """프레임 하나를 감지하고 (화면, [(경보, 이벤트)]) 를 반환"""
        self.frame_no += 1
        events = []

        if self.fire_model.enabled and self.frame_no % FIRE_EVERY == 0:
            events.append((self.fire, self.fire.update(*self.fire_model.detect(frame))))
        events.append((self.light, self.light.update(*self.light_meter.check(frame))))

        on = [a for a in self.alarms if a.on]
        reasons = [r for a in on for r in a.reasons]
        view = hud.draw_env(frame, self.fire_model.boxes, {
            "alarm": bool(on),
            "reasons": reasons,
            "progress": max(self.fire.progress, self.light.progress),
            "checking": "fire" if self.fire.progress >= self.light.progress else "light",
            "fps": fps, "ms": self.fire_model.ms, "camera": self.camera,
            "events": self.fire.events + self.light.events,
            "alarm_sec": max((a.seconds for a in on), default=0),
            "brightness": self.light_meter.brightness, "dark_level": DARK_LEVEL,
            "fire_enabled": self.fire_model.enabled,
        })
        return view, events
