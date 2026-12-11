# OpenVINO CPU 추론 최적화 보고서

- 작성일: 2026-12-11
- 브랜치: `feature/cpu-performance-optimization` (Baseline: `6142ee4`)
- 환경: Windows 11, i5-1035G4 (4C/8T), RAM 8.3GB, Python 3.13.7, torch 2.14.0+cpu, ultralytics 8.4.231, **openvino 2026.5.1**, CPU 전용
- GPU/CUDA/Intel GPU/NPU 미사용

---

## 1. 목적 및 배경

1차/2차 소프트웨어 최적화 후에도 전체 처리 시간의 ~95%가 YOLO CPU 추론이다.
조장 검토 결과에 따라 Intel CPU 전용 가속 백엔드(OpenVINO FP32)를 실험했다.

## 2. 모델 변환

`tools/export_openvino.py` (Ultralytics 공식 `yolo export format=openvino` 사용):

| 모델 | 원본 | 변환본 | 크기 | 비고 |
|---|---|---|---|---|
| ppe_n.pt (YOLO11n, 29클래스 출력) | 5.2MB | `ppe_n_openvino_model/` (xml+bin) | 10.3MB | imgsz=640, FP32 |
| fire_n.pt (YOLO26n) | 5.2MB | `fire_n_openvino_model/` | 9.6MB | 동일 |

- INT8/FP16 양자화·해상도 변경·재학습 없음. 원본 `.pt` 미수정.
- ultralytics OpenVINO 백엔드는 Windows에서 `INFERENCE_PRECISION_HINT=f32`, `PERFORMANCE_HINT=LATENCY`로 컴파일 (`nn/backends/openvino.py` 확인).

## 3. 백엔드 선택 구조

`config.py INFERENCE_BACKEND` + `hardware.find_model()`:

- `auto`(기본): NCNN > PyTorch `.pt` — **OpenVINO 자동 선택 안 함** (아래 정확도/성능 근거)
- `openvino`: 변환본 사용, 패키지/변환본/파일 누락/로딩 실패 시 `.pt`로 Fallback + 콘솔 안내
- `pytorch`/`ncnn`: 각 백엔드만 사용, 없으면 `.pt` Fallback
- `hardware.load_yolo()`: 모델 로딩 실패 시 같은 이름 `.pt`로 1회 재시도
- `detectors/*`: 생성 시 **init 워밍업 predict 1회** — OpenVINO 컴파일이 카메라 워커 스레드 안에서 동시에 일어나 지연/교착(실측 900초 타임아웃 1회 관측)하는 것을 방지

## 4. 성능 측정 (교차 측정, torch_threads=4, cv2=1)

측정: `benchmarks/compare_backends.py` + `cpu_threads.py --backend`. 별도 프로세스, A→B 교차, 워밍업 후 측정.

### 4.1 단독 추론 (single, iters=25)

| 백엔드 | PPE mean | fire mean |
|---|---|---|
| torch rep0/rep1 | 262 / 166ms | 229 / 158ms |
| openvino rep0/rep1 | 216 / 140ms | 175 / 168ms |

→ 단독에서는 OpenVINO가 약 10~20% 빠른 경향(반복 간 변동 큼).

### 4.2 동시 추론 — 카메라 2대 모드 (concurrent, 15초 처리량, 3회 교차)

| rep | torch total fps | openvino total fps |
|---|---|---|
| 1 | 11.27 | 10.20 |
| 2 | 11.67 | 10.27 |
| 3 | 11.53 | 10.53 |
| **평균** | **11.49** | **10.33** |

→ **PyTorch가 약 11% 더 높은 처리량.** OpenVINO는 자체 스레드 풀(기본=전체 코어)과 predictor prefetch 스레드를 사용해 두 모델 동시 실행 시 경합이 발생한다. `torch.set_num_threads`는 OpenVINO에 적용되지 않는다(별도 스레드 관리).

### 4.3 직렬 추론 — 카메라 1대 모드 (serial pair)

| 백엔드 | pair mean rep0/rep1 |
|---|---|
| torch | 233 / 306ms |
| openvino | 240 / 256ms |

→ 차이 없음(편차 범위).

### 4.4 리소스

| 백엔드 | RSS (concurrent) | 모델 파일 |
|---|---|---|
| torch | ~465MB | .pt 5.2MB×2 |
| openvino | ~691MB | IR 10.3+9.6MB (+런타임 ~200MB) |

## 5. 감지 결과 동치성 (`benchmarks/backend_equiv.py`, conf=0.01 raw)

자산 이미지 2장 + 변형/합성 총 12프레임, 클래스+IoU(≥0.5) 매칭:

| 모델 | 매칭 쌍 | count 차이 합 | 미매칭 | max conf 차 | min IoU | PPE 위반 판정 불일치 |
|---|---|---|---|---|---|---|
| ppe_n | 78 | 12 | 34 | **0.314** | 0.546 | **0** |
| fire_n | 26 | 10 | 24 | 0.116 | 0.532 | - |

- **bit-동일하지 않다** — OpenVINO 그래프 최적화로 수치가 달라져 저확신 구간의 박스 수/좌표/conf가 차이 난다.
- 앱 적용 임계값(min_conf)에서는 탐지 수 차이가 프레임당 0~2개, `check_violation` 위반 판정은 전 프레임 일치.
- **검증 데이터셋(data.yaml/val 이미지)이 저장소에 없어 mAP50/mAP50-95 비교는 불가** — 동치성 검증으로 대체했으며 실제 정확도 검증은 미완료.

## 6. 한글·공백 경로

프로젝트 내부 `한글 경로 테스트/바탕 화면/PBL Vision/`에서 실제 모델로 검증:

- `ppe_n.pt` 로딩+추론: 정상 (10 boxes)
- `ppe_n_openvino_model/` 디렉터리 로딩+추론: 정상 (12 boxes)
- 한글 파일명 스냅샷 쓰기: 정상

## 7. 장시간 안정성

`benchmarks/stress.py`(비추론 경로): 10분/83,268회 — RSS 증가 없음, 캐시 상한 정상.
`benchmarks/longrun_infer.py`(실제 YOLO 동시 추론, 600초/백엔드):

| 백엔드 | 총 추론 수(ppe+fire) | 오류 | 스레드 수 | RSS 추이 | 비고 |
|---|---|---|---|---|---|
| torch | 2,901+2,545=5,446 | 0 | 33~36 안정 | 361→133MB(트리밍) | torch_threads=4 |
| openvino | 2,804+2,752=5,556 | 0 | 52~55 안정 | 709→259MB(트리밍) | torch_threads=2* |

\* ultralytics는 openvino 포맷 로드 시 `torch.set_num_threads(min(2, n))`을 적용한다(predictor.py:586) — OpenVINO 추론 자체는 자체 스레드 풀 사용.
두 백엔드 모두 10분간 오류 없이 안정적이며 메모리 누수 징후는 관찰되지 않았다(해당 구간 기준).

## 8. 최종 적용 판단

| 조건 | 결과 |
|---|---|
| PyTorch 대비 반복 측정 개선 | 단독 O(10~20%), **동시 X(PyTorch +11%)**, 직렬 = |
| 동시 추론 개선 | **없음 — 오히려 PyTorch 우위** |
| P95 악화 | openvino p95가 단독에서 더 변동 큼 |
| 감지 정확도 | 데이터셋 없어 mAP 미검증, 동치성은 저확신 구간에서 차이 존재 |
| 안전 클래스 Recall | 미검증 |
| 경보 판정 | 테스트 프레임에서 일치 |
| 한글 경로 | 정상 |
| 미설치 환경 | `.pt` Fallback 정상 |
| 회귀 테스트 | 96 passed |

**결론: OpenVINO는 기본 백엔드로 채택하지 않는다.** 핵심 사용 시나리오(카메라 2대 동시 추론)에서 PyTorch가 더 빠르고, 메모리도 적게 사용한다. 단독 추론에서는 이득이 있으나 실제 앱은 항상 두 모델을 돌리므로 실익이 없다.
`INFERENCE_BACKEND = "openvino"` 실험 옵션으로만 제공한다. 팀이 실제 검증 데이터로 mAP를 확인하고 단일 모델 워크로드가 생기면 재검토 가능.

## 9. 미검증 항목

- mAP50/mAP50-95, 클래스별 Recall (검증 데이터셋 필요 — 팀원 요청)
- 실제 카메라 2대 + 장시간(30분~1시간) 실기 구동
- 시연용 노트북 사양에서의 재측정
- ONNX Runtime 등 다른 CPU 백엔드
- OpenVINO 스레드 수 제한(ultralytics가 API 미노출 — 내부 수정 없이 적용 불가)

## 10. 개인 개발 기여

- OpenVINO FP32 변환 파이프라인(`tools/export_openvino.py`) 구축
- 백엔드 선택/Fallback 구조(`INFERENCE_BACKEND`, `find_model`, `load_yolo`, `fallback_model`)
- detector init 워밍업으로 OpenVINO 컴파일 경합 제거
- config.py 스레드 설정 + 환경변수 우선순위/검증 로직
- 교차 측정 벤치마크 3종(`compare_backends`, `cpu_threads --backend`, `longrun_infer`)과 동치성 검증(`backend_equiv`)
- 한글/공백 경로 실모델 검증, 테스트 19건 추가
- 본 문서 및 설치/검증/PR 분리 가이드, README 갱신
