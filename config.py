"""
공통 설정 — 숫자·경로를 바꿀 때는 이 파일만 고친다.
기능별 설정은 구역(# --- ... ---)으로 나눠 두었으니, 자기 담당 구역만 수정하면 충돌이 줄어든다.
"""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent   # 모델/기록 경로의 기준 (어디서 실행해도 됨)

# --- 카메라 ---
# 'python safety_alarm.py [사람 안전] [공장 안전]'
_args = [int(a) for a in sys.argv[1:] if a.isdigit()]
PPE_CAMERA = _args[0] if len(_args) > 0 else 0
ENV_CAMERA = _args[1] if len(_args) > 1 else 1
IMGSZ = 640                       # 모델 입력 크기
VIEW_HEIGHT = 480                 # 두 화면을 나란히 붙일 때의 높이

# --- 사람 안전 (PPE) : detectors/ppe.py ---
CONF_TABLE = {                    # 클래스별 최소 확신도 (착용 장비는 조금 낮게 잡아야 놓치지 않음)
    "Person": 0.35,
    "Hardhat": 0.30,
    "Safety Vest": 0.30,
    "NO-Hardhat": 0.45,
    "NO-Safety Vest": 0.45,
}
PPE_ON_FRAMES = 5                 # 연속 몇 프레임 위반이면 경고 ON
PPE_OFF_FRAMES = 15               # 연속 몇 프레임 정상이면 경고 OFF

# --- 공장 안전: 화재/연기 : detectors/fire.py ---
FIRE_CLASSES = {                  # 모델의 클래스 이름(소문자) -> 경고 이유
    "fire": "화재 감지",
    "flame": "화재 감지",
    "smoke": "연기 감지",
}
FIRE_CONF = {"화재 감지": 0.40, "연기 감지": 0.45}  # 이유별 최소 확신도
FIRE_ON_FRAMES = 3                # 화재는 위험하니 더 빨리 경고
FIRE_OFF_FRAMES = 30              # 불이 꺼진 뒤 충분히 확인하고 경고 해제
FIRE_EVERY = 1                    # 화재 모델을 몇 프레임마다 돌릴지 (느리면 2~3으로)

# --- 공장 안전: 조도 : detectors/light.py ---
DARK_LEVEL = 60                   # 화면 평균 밝기(0~255)가 이보다 낮으면 '조도 부족'
LIGHT_ON_FRAMES = 30              # 잠깐 가려지는 건 무시 (약 1~3초)
LIGHT_OFF_FRAMES = 30

# --- 경고등 릴레이 : hardware.py ---
RELAY_PINS = {"PPE": 17, "FIRE": 17, "LIGHT": 17}   # 경보별 GPIO 번호 (같은 경고등이면 모두 17)
RELAY_ON_HIGH = True              # 'pinctrl set 17 op dh'에서 켜졌으면 True

# --- 기록 / 알림 : events.py ---
LOG_DIR = BASE_DIR / "violations" # 위반 사진/기록 저장 폴더
SNAPSHOT_INTERVAL = 10            # 경고가 계속될 때 몇 초마다 사진을 추가로 저장할지
LOG_HEADER = ["시간", "종류", "상태", "이유", "사진"]
ALERT_TITLE = {"PPE": "안전 경고", "FIRE": "화재 경고", "LIGHT": "조도 경고"}

# --- 추론 백엔드 / CPU 스레드 : hardware.py ---
INFERENCE_BACKEND = "auto"   # "auto" | "pytorch" | "openvino" | "ncnn"
                              # auto = NCNN(설치+모델 있음) > PyTorch .pt (OpenVINO는 검증 전까지 자동 선택 안 함)
                              # openvino = *_openvino_model 사용, 없으면 .pt로 자동 Fallback
CPU_THREADS = None           # torch intra-op 스레드 수. None=자동(라이브러리 기본값=물리코어), 정수=고정값
INTEROP_THREADS = None       # torch inter-op 스레드 수. None=기본값
CV2_THREADS = None           # OpenCV 스레드 수. None=기본값(ultralytics 적용값)
