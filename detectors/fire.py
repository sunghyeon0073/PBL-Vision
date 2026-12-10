"""2번 카메라: 화재·연기 감지 (fire_n 모델)"""
import time

from ultralytics import YOLO

from config import FIRE_CLASSES, FIRE_CONF, IMGSZ


class FireModel:
    """화재 모델 하나. 모델이 없거나 클래스가 맞지 않으면 enabled=False 로 건너뛴다."""

    def __init__(self, model_path):
        self.model = None
        self.boxes = []          # 모델을 건너뛴 프레임에도 직전 박스를 그리기 위해 보관
        self.ms = 0.0
        if model_path is None:
            print("화재 모델(fire_n.pt)이 없어 화재 감지를 건너뜁니다. 조도 감지만 동작합니다.")
            return
        self.model = YOLO(str(model_path))
        self.ids = [i for i, n in self.model.names.items() if n.lower() in FIRE_CLASSES]
        if not self.ids:
            print(f"화재 모델 클래스 {list(self.model.names.values())} 중 FIRE_CLASSES와 맞는 이름이 없어 화재 감지를 건너뜁니다.")
            self.model = None
        self.min_conf = min(FIRE_CONF.values())
        self._names = self.model.names if self.model is not None else {}

    @property
    def enabled(self):
        return self.model is not None

    def detect(self, frame):
        """반환: (감지 여부, 이유 리스트). 박스는 self.boxes 에 저장"""
        t0 = time.time()
        result = self.model.predict(frame, imgsz=IMGSZ, conf=self.min_conf,
                                    classes=self.ids, verbose=False)[0]
        self.ms = (time.time() - t0) * 1000
        boxes, reasons = [], set()
        # 텐서→파이썬 변환을 박스별이 아니라 한 번에
        box_data = result.boxes
        if box_data is not None and len(box_data) > 0:
            cls_np = box_data.cls.detach().cpu().numpy()
            conf_np = box_data.conf.detach().cpu().numpy()
            xyxy_np = box_data.xyxy.detach().cpu().numpy()
            for i in range(len(cls_np)):
                name = self._names[int(cls_np[i])].lower()
                reason = FIRE_CLASSES[name]
                cf = float(conf_np[i])
                if cf >= FIRE_CONF[reason]:
                    boxes.append((name, cf, xyxy_np[i].tolist()))
                    reasons.add(reason)
        self.boxes = boxes
        reasons = sorted(reasons)
        return bool(reasons), reasons
