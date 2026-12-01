# 작업 인수인계 (Claude용) — 화재 모델

> **2026-12-01 구조 변경**: 이 문서는 `Su/SafeWatch-main/` 폴더 시절에 쓴 것입니다. 지금은 PBL-Vision 저장소 루트로 합쳐졌습니다.
> - 화재 감지 코드: `detectors/fire.py`, 설정값: `config.py`의 화재 구역
> - 모델: 루트의 `fire_n.pt`, `fire_n_ncnn_model/` / 학습: `training/`
> - 카메라 1대로 사람 안전 + 화재를 같이 볼 때: `python safety_alarm.py 0 0`
> - 아래 본문의 `safety_alarm.py` 안 설정(`FIRE_EVERY`, `FIRE_CONF` 등)은 이제 `config.py`에 있습니다.

> 새 컴퓨터에서 이 저장소를 받은 뒤 Claude에게 "HANDOFF.md 읽고 이어서 작업해줘"라고 하면 된다.
> 작업이 끝나면 이 파일의 "지금까지 한 것"과 "해야 할 것"을 최신 상태로 고쳐서 같이 커밋할 것.

## 프로젝트
- 라즈베리파이 + 웹캠 + YOLO로 만드는 안전관리 워쳐 프로그램 (GitHub: Sua-su/SafeWatch, 브랜치 main).
- 감지 두 가지:
  1. **사람 안전**: 안전모·안전조끼 착용 여부
     - 모델: `ppe_n_ncnn_model/` (또는 `ppe_n.pt`)
     - 클래스: Person / Hardhat / Safety Vest / NO-Hardhat / NO-Safety Vest
  2. **공장 안전**: 화재·연기 (라이터 불 정도까지)
     - 모델: `fire_n_ncnn_model/` (또는 `fire_n.pt`)
     - 클래스: 0=smoke, 1=fire
- 위반 시 GPIO 17 릴레이(`pinctrl`)로 경고등 ON, `violations/`에 사진과 `log.csv` 기록.
- **실제 실행 환경은 라즈베리파이(64bit Raspberry Pi OS)**. 개발 PC는 코드 수정·모델 학습용.
- 라즈베리파이 접속/실행 정보 (같은 네트워크에서):
  - SSH: `ssh pbl-pi@192.168.0.10`
  - 설치 폴더는 `~/SafeWatch`. 실행: `cd ~/SafeWatch && source venv/bin/activate && DISPLAY=:0 QT_QPA_PLATFORM=xcb python safety_alarm.py`
  - **`~/safety`는 다른 사람이 PPE(안전모·조끼) 테스트에 쓰는 폴더라 절대 덮어쓰거나 지우지 말 것.** PPE 모델이 필요하면 거기서 복사만 해 올 것.
  - 같은 파이에서 돌리므로 `~/safety` 프로그램과 동시에 실행하지 말 것 (웹캠 /dev/video0과 GPIO 17 릴레이를 함께 씀).
  - 위반 사진 가져오기 (PC PowerShell): `scp -r pbl-pi@192.168.0.10:~/SafeWatch/violations $HOME\Downloads\` → `start $HOME\Downloads\violations`
  - 메인 스크립트 이름은 `ppl.py` → `safety_alarm.py`로 바꿈 (2026-12-01, 파이에서 쓰던 명령 형식에 맞춤)
- `requirements.txt`는 라즈베리파이용. `requirements-mac.txt`는 이전 Intel Mac 전용(torch 2.2.2 고정)이니 다른 컴퓨터에서는 쓰지 말 것.
- 모델 가중치(`.pt`, `*_ncnn_model/`)와 `runs/`는 git에 올리는 방침 (.gitignore에서 일부러 뺐음).

## 파일
| 파일 | 내용 |
|---|---|
| `safety_alarm.py` | 메인 프로그램. PPE + 화재 감지, 경보 2개(PPE 5프레임 ON/15프레임 OFF, 화재 3프레임 ON/30프레임 OFF), 릴레이, 기록. 두 모델 중 있는 것만 동작 |
| `fire_n.pt`, `fire_n_ncnn_model/` | 학습 완료된 화재/연기 모델 (safety_alarm.py와 같은 폴더에 있어야 함) |
| `runs/detect/fire_n/results.csv` | 화재 모델 학습 기록 (epoch별 지표) |
| `training/train_fire.py` | Kaggle D-Fire 데이터셋을 kagglehub로 받아 `yolo26n.pt`로 학습 → 저장소 루트에 `fire_n.pt` + `fire_n_ncnn_model/` 생성 |
| `training/train_fire_colab.ipynb` | GPU가 없을 때 Google Colab에서 학습하는 노트북 |

## 지금까지 한 것
- `safety_alarm.py`에 화재/연기 감지 추가 완료. `pinctrl`이 없는 PC에서는 릴레이 제어만 건너뜀.
- 데이터셋: D-Fire (`sayedgamal99/smoke-fire-detection-yolo`, 2.84GB, CC0). train 14,122 / val 3,099 / test 4,306장. Kaggle 로그인 없이 받아짐.
- 이전 Intel Mac(torch 2.2.2)에서는 NCNN 변환이 실패했음 (`KeyError: 'feats'`, pnnx `FileNotFoundError`) → 환경 문제였음.
- **화재 모델 본 학습 완료 (2026-11-26, Google Colab GPU)**
  - `yolo26n.pt` 시작, 60 epoch, imgsz 640, ultralytics 8.4.219
  - val 최고 mAP50 0.787 / mAP50-95 0.464 (52 epoch), 마지막 epoch P 0.788 / R 0.719
  - Colab에서는 NCNN 변환 성공 (`end2end: false`, 입력 640 고정)
  - 결과물: `fire_n.pt`, `fire_n_ncnn_model/`, `runs/detect/fire_n/results.csv` → 저장소 루트에 배치해서 커밋함
- 2026-12-01 `safety_alarm.py` 수정
  - PPE 모델이 없어도 죽지 않고 화재 감지만 동작 (둘 다 없으면 안내 후 종료)
  - 모델 경로와 `violations/`를 `safety_alarm.py`가 있는 폴더 기준으로 변경 (어느 위치에서 실행해도 됨)
- 카메라는 **USB 웹캠** (`cv2.VideoCapture(0)`, CSI 카메라/picamera2는 쓰지 않음).

## 해야 할 것
1. 라즈베리파이에서 `git pull` 후 `safety_alarm.py` 실행해 화재 모델이 실제로 로드·감지되는지 확인 (라이터 불, 연기로 테스트).
   - 개발 PC(Windows)에는 Python이 없어 아직 실행 테스트는 못 했음.
2. 파이에서 속도(화면 왼쪽 위 ms) 확인. 느리면:
   - `FIRE_EVERY`를 2~3으로 올리기
   - 그래도 느리면 파이에서 작은 입력으로 다시 변환:
     `python -c "from ultralytics import YOLO; YOLO('fire_n.pt').export(format='ncnn', imgsz=416)"` 후 `IMGSZ`도 같이 맞추기
3. 오탐/미탐에 맞춰 `FIRE_CONF`(화재 0.40, 연기 0.45) 조정.
4. 사람 안전 모델 `ppe_n_ncnn_model/` 가져와서 루트에 두기.
5. (선택) `FIRE_EVERY` ≥ 2일 때 건너뛴 프레임에도 이전 화재 박스가 그려지는 문제, 모니터 없이(SSH) 실행할 때 `cv2.imshow` 끄는 옵션.

## 아직 없는 것
- 사람 안전 모델 `ppe_n_ncnn_model/` (또는 `ppe_n.pt`): 저장소에 없음. 사용자가 원래 만든 곳에서 복사해 와야 함.
