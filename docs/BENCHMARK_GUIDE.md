# 벤치마크 가이드 (작업용 PC)

카메라와 라즈베리파이 없이 전체 파이프라인의 CPU 비용을 측정한다.
모델 가중치(`ppe_n.pt`, `fire_n.pt`)가 저장소 루트에 있어야 YOLO 추론 벤치마크가 실행된다.

## 환경

```powershell
cd PBL-Vision
python -m venv --system-site-packages venv   # torch 등 전역 패키지 재사용 시
.\venv\Scripts\Activate.ps1
pip install opencv-python-headless pytest psutil ultralytics
```

(프로젝트 venv는 이미 `venv/`에 생성되어 있다.)

## 실행

```powershell
# 전체 벤치마크
python -m benchmarks.run_benchmarks --tag baseline
python -m benchmarks.run_benchmarks --tag optimized

# 일부만
python -m benchmarks.run_benchmarks --tag optimized --only hud,light,yolo

# 비교표 + CSV 생성
python -m benchmarks.compare baseline optimized
```

결과 위치: `benchmarks/results/latest_<tag>.json`, `<tag>_<timestamp>.json`, `comparison_<A>_vs_<B>.csv`

## 측정 항목과 의미

| 이름 | 측정 내용 | 비고 |
|---|---|---|
| `hud_draw*` / `hud_draw_env*` | `hud.draw`/`draw_env` 1회 | kind=mock — 모델 없이 HUD만 |
| `hud_no_signal`, `hud_switch_hint` | 오류 화면/전환 힌트 렌더링 | |
| `compose_2cam`/`compose_1cam_dup` | `side_by_side` hconcat | |
| `check_violation*` | PPE 위반 판정 후처리 | µs 단위 |
| `light_check` | 조도 계산 1회 | |
| `alarm_update` | Alarm 상태 갱신 | |
| `jpeg_encode(_write)` | JPEG 인코딩/저장 | |
| `save_snapshot` | 스냅샷 전체(인코딩+쓰기+CSV) | async 이전의 동기 비용 |
| `handle_event_enqueue` | `handle_event()` 진입점 | async 후에는 큐 투입 비용(≈0) |
| `recorder_process_item` | 레코더 스레드의 이벤트 1건 처리 | async 이후에만 존재 |
| `pipeline_1cam_no_yolo` | 단일캠 프레임의 비추론 파이프라인 | |
| `yolo_ppe_predict`/`yolo_fire_predict` | 실제 모델 `predict` | kind=real_model |

## 측정 조건 (모든 벤치 공통)

- 입력: `make_frame()` 결정적 난수 프레임 640×480, `make_dets()` 고정 검출 목록
- 워밍업 20회(모델은 5회), 반복 200회(모델/무거운 항목 50~100회)
- `time.perf_counter()` 기준, 결과는 mean/P50/P95/P99/min/max/fps
- CPU/메모리 스냅샷은 `psutil`로 각 벤치 전후 기록
- torch 스레드 수는 기본값 — 실행 간 부하에 따라 YOLO 수치는 ±20% 변동 가능

## 결과 해석

- `improvement_pct = (A.mean - B.mean)/A.mean × 100` — 양수면 B가 빠름.
- `handle_event_enqueue`의 100% 개선은 "메인 루프 점유 제거"를 의미하며 실제 작업은 `recorder_process_item`에서 수행됨 — 두 값을 합쳐 해석할 것.
- `yolo_*`는 코드 변경이 없으므로 차이는 측정 편차 — 성능 개선으로 해석하지 말 것.
- 절대값은 PC CPU 기준. 라즈베리파이는 코어/클럭이 다르므로 Pi에서는 `RASPBERRY_PI_VALIDATION.md` 절차로 재측정.

## CPU 스레드 스윕 (CPU 환경 추가)

```powershell
python -m benchmarks.cpu_threads_sweep --tag cpu_threads
```

설정(torch 스레드 × cv2 스레드 × 단독/동시/직렬 모드)별로 **별도 프로세스**를 실행해
스레드 경합 영향을 측정한다. 결과: `benchmarks/results/<tag>_*.json`.

## 장시간 안정성

```powershell
python -m benchmarks.stress --minutes 10
```

HUD/조도/합성/이벤트 큐를 반복하며 RSS·CPU%·스레드 수·캐시 크기를 주기적으로 기록한다.

## 회귀 테스트

```powershell
python -m pytest tests -q
```

73개 테스트: 후처리, Alarm, 조도, HUD(원본 비변경/스레드 안전/픽셀 비교), 이벤트 순서·종료, 카카오 Mock, CameraWorker/Failover, 장부 무결성.
