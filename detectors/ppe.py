"""1번 카메라: 사람 안전 — 안전모·안전조끼 착용 여부"""
import time

from ultralytics import YOLO

import hud
from alarm import Alarm
from config import CONF_TABLE, IMGSZ, PPE_OFF_FRAMES, PPE_ON_FRAMES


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
        """프레임 하나를 감지하고 (화면, [(경보, 이벤트)]) 를 반환"""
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
