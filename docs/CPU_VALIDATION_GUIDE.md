# CPU 환경 검증 가이드 (일반 PC / 노트북)

프로젝트의 주요 실행 환경: **일반 Windows PC 및 노트북의 CPU 기반 AI 객체 탐지**.
GPU/CUDA 없이 PyTorch CPU로 YOLO를 실행한다. 라즈베리파이도 선택적 호환 환경으로 동작한다
(`docs/RASPBERRY_PI_VALIDATION.md` 참조).

## 1. 환경 구성

권장 사양(참고): 4코어 이상 CPU, RAM 8GB 이상. 낮은 사양도 동작하지만 추론 FPS가 낮아진다.

```powershell
cd PBL-Vision
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

`requirements.txt`에는 `ultralytics`, `opencv-python`, `pillow`, `numpy`, `requests`, `psutil`(벤치마크용)가 포함된다.
모델 파일 `ppe_n.pt`, `fire_n.pt`(및 선택적 `fire_n_ncnn_model/`)가 저장소 루트에 있어야 한다.

## 2. CPU 전용 실행 및 추론 백엔드

기본이 CPU 전용이다. GPU 관련 환경변수 불필요.
추론 백엔드는 `config.py`의 `INFERENCE_BACKEND`로 선택한다:

| 값 | 동작 |
|---|---|
| `"auto"` (기본) | NCNN(설치+모델 있음) → PyTorch `.pt`. OpenVINO는 자동 선택 안 함 |
| `"pytorch"` | `.pt`만 사용 |
| `"openvino"` | `*_openvino_model` 사용, 없으면 `.pt` Fallback |
| `"ncnn"` | `*_ncnn_model` 사용, 없으면 `.pt` Fallback |

OpenVINO를 쓰려면:

```powershell
pip install -r requirements-openvino.txt
python tools/export_openvino.py      # *_openvino_model/ 생성
# config.py에서 INFERENCE_BACKEND = "openvino"
```

자세한 내용: `docs/OPENVINO_INSTALL_GUIDE.md`.

## 3. CPU 스레드 설정 (선택)

`config.py` 또는 환경변수로 조정한다(환경변수 우선):

```python
# config.py
CPU_THREADS = None        # torch intra-op. None=자동(기본값), 정수=고정
INTEROP_THREADS = None
CV2_THREADS = None
```

```powershell
# 환경변수 (config.py보다 우선)
$env:PBL_TORCH_THREADS=2
python safety_alarm.py
```

- 미설정 시 라이브러리 기본값(torch=물리 코어 수)이 유지된다.
- 잘못된 값(숫자 아님, 0 이하, 소수, 코어 수 초과)은 경고 후 무시된다.
- OpenVINO는 자체 스레드 풀을 사용하므로 torch 스레드 설정이 적용되지 않는다.
- 스레드 수 조정 전 `python -m benchmarks.cpu_threads_sweep`로 해당 장비에서 측정 권장.

## 4. 카메라 실행

```powershell
python safety_alarm.py          # 카메라 2대 (PPE=0번, ENV=1번)
python safety_alarm.py 0 0      # 카메라 1대 모드 (한 카메라로 모두 감지)
python safety_alarm.py 1 0      # 카메라 번호 지정
```

웹캠이 없으면 감지 없이 실행되지 않으므로, 벤치마크/테스트는 Mock으로 검증한다.

## 5. 벤치마크

```powershell
# 전체 벤치마크 (모델 파일 필요)
python -m benchmarks.run_benchmarks --tag mytag

# 백엔드 비교 (torch vs openvino, *_openvino_model 필요)
python -m benchmarks.compare_backends --tag backend_cmp
python -m benchmarks.backend_equiv          # 탐지 결과 동치성
python -m benchmarks.longrun_infer --backend openvino --seconds 600  # 장시간 추론

# 일부만
python -m benchmarks.run_benchmarks --tag mytag --only hud,light,yolo

# CPU 스레드 스윕 (설정별 서브프로세스, 수 분 소요)
python -m benchmarks.cpu_threads_sweep --tag sweep1

# 장시간 안정성 (10분)
python -m benchmarks.stress --minutes 10

# 비교표
python -m benchmarks.compare baseline optimized
```

결과: `benchmarks/results/*.json`. 자세한 항목 설명은 `docs/BENCHMARK_GUIDE.md` 참조.

## 6. 회귀 테스트

```powershell
python -m pytest tests -q
```

카메라/GPIO/카카오 실연동은 Mock으로 검증된다(실제 전송 없음).

## 7. 최적화 전후 비교

1. `git switch`로 비교 대상 브랜치를 오가며 `run_benchmarks --tag before/after` 실행
   (또는 `orig_backup/` 사본을 별도 폴더에서 실행).
2. `python -m benchmarks.compare before after`로 CSV 생성.
3. `yolo_*` 수치는 실행 간 ±30% 변동이 있으므로 **min/p25 기준**으로 비교하고,
   동일 조건 반복 측정으로 확인한다.

## 8. CPU/RAM 사용량 확인

```powershell
# 벤치마크 시 자동 기록: results JSON의 process_stats
# 실시간 확인:
python -c "import psutil; p=psutil.Process(); print(p.memory_info().rss/2**20,'MB', p.num_threads(),'threads')"
# 또는 작업 관리자 / Get-Process python
```

`benchmarks/stress.py` 결과(JSON)에 시간대별 RSS/CPU%/스레드 수가 기록된다.

## 9. 시연 전 검증 체크리스트

- [ ] `python -m pytest tests -q` 전체 통과
- [ ] `python safety_alarm.py 0 0`로 카메라 1대 모드 실행 → 두 감지 화면 표시
- [ ] 카메라 2대 모드 실행 → PPE/FIRE·LIGHT 화면 표시, FPS/ms 값 정상
- [ ] 안전모 미착용 시 PPE 경보 ON → 스냅샷/CSV/카카오 확인
- [ ] 조명 차단 시 LIGHT 경보, `python ledger.py verify` 통과
- [ ] 장시간(30분+) 실행 시 작업 관리자에서 메모리 증가 없음 확인
- [ ] 필요 시 `PBL_TORCH_THREADS` 조정 후 FPS 비교

## 10. 오류 발생 시

| 증상 | 확인 |
|---|---|
| `ppe_n.pt이 없어` | 모델 파일이 저장소 루트에 있는지 |
| 카메라 안 열림 | 다른 앱이 카메라 점유 중인지, `python safety_alarm.py 1 0`으로 번호 변경 |
| 추론이 매우 느림 | 작업 관리자 CPU 사용률 확인 — 다른 부하 프로세스 종료, `PBL_TORCH_THREADS` 조정 |
| 한글 깨짐 | Windows는 나눔고딕 등 기본 폰트 사용 — HUD는 PIL 기본 폰트라 한글 정상 |
| `torch.set_num_interop_threads` 경고 | inter-op은 시작 후 변경 불가 — 프로그램 시작 전 env 설정 |
| 카카오 알림 안 옴 | `kakao_notify.py` 설정 파일/토큰 확인, `python kakao_notify.py test` |
