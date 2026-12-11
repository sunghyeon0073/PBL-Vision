"""1번 카메라: 사람 안전 — 안전모·안전조끼 착용 여부"""
import time

import numpy as np

import hud
from alarm import Alarm
from config import CONF_TABLE, IMGSZ, PPE_OFF_FRAMES, PPE_ON_FRAMES
from hardware import load_yolo


def center_in(box, area):
    """box의 중심점이 area 안에 있는지"""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return area[0] <= cx <= area[2] and area[1] <= cy <= area[3]


def check_violation(dets):
    """
    dets: [(클래스명, [x1,y1,x2,y2]), ...]
    반환: (위반 여부, 이유 리스트)
    """
    persons, helmets, vests = [], [], []
    names = set()
    for n, b in dets:
        names.add(n)
        if n == "Person":
            persons.append(b)
        elif n == "Hardhat":
            helmets.append(b)
        elif n == "Safety Vest":
            vests.append(b)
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
        self.model = load_yolo(model_path)   # 변환본 로딩 실패 시 .pt로 자동 Fallback
        self.ids = [i for i, n in self.model.names.items() if n in CONF_TABLE]
        if not self.ids:
            raise ValueError(f"PPE 모델 클래스 {list(self.model.names.values())} 중 CONF_TABLE과 맞는 이름이 없습니다.")
        self.min_conf = min(CONF_TABLE.values())
        self._names = self.model.names          # 클래스 id -> 이름 조회용 (매 프레임 재조회 방지)
        self.camera = camera
        self.alarm = Alarm("PPE", PPE_ON_FRAMES, PPE_OFF_FRAMES)
        self.alarms = [self.alarm]
        # 첫 추론(모델 워밍업·OpenVINO 컴파일)을 생성 스레드에서 미리 수행한다.
        # 워커 스레드에서 처음 predict하면 컴파일이 카메라 루프 안에서 일어나고,
        # 두 감지기가 동시에 컴파일하면 지연/교착 위험이 있다.
        self.model.predict(np.zeros((IMGSZ, IMGSZ, 3), np.uint8), imgsz=IMGSZ,
                           conf=self.min_conf, classes=self.ids, verbose=False)

    def __call__(self, frame, fps):
        """프레임 하나를 감지하고 (화면, [(경보, 이벤트)]) 를 반환"""
        t0 = time.time()
        result = self.model.predict(frame, imgsz=IMGSZ, conf=self.min_conf,
                                    classes=self.ids, verbose=False)[0]
        ms = (time.time() - t0) * 1000

        # 텐서→파이썬 변환을 박스별이 아니라 한 번에 (CPU→GPU 동기화/슬라이스 오버헤드 절감)
        dets, boxes = [], []
        box_data = result.boxes
        if box_data is not None and len(box_data) > 0:
            cls_np = box_data.cls.detach().cpu().numpy()
            conf_np = box_data.conf.detach().cpu().numpy()
            xyxy_list = box_data.xyxy.detach().cpu().numpy().tolist()   # 전체를 한 번에 변환
            for i in range(len(cls_np)):
                n = self._names[int(cls_np[i])]
                cf = float(conf_np[i])
                if cf >= CONF_TABLE[n]:
                    xyxy = xyxy_list[i]
                    dets.append((n, xyxy))
                    boxes.append((n, cf, xyxy))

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
