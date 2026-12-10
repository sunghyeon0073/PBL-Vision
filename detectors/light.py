"""2번 카메라: 조도(밝기) 부족 감지"""
import cv2

from config import DARK_LEVEL


class LightMeter:
    def __init__(self):
        self.brightness = None

    def check(self, frame):
        """흑백 평균 밝기 (작게 줄여서 계산, 흔들림 줄이려고 평균을 부드럽게). 반환: (어두움 여부, 이유 리스트)"""
        gray = cv2.cvtColor(cv2.resize(frame, (160, 120)), cv2.COLOR_BGR2GRAY)
        # cv2.mean은 np.mean과 1e-14 이내로 동일한 값을 주지만 중간 배열 할당이 없다
        b = float(cv2.mean(gray)[0])
        self.brightness = b if self.brightness is None else 0.8 * self.brightness + 0.2 * b
        dark = self.brightness < DARK_LEVEL
        return dark, ["조도 부족"] if dark else []
