# CPU 환경 추가 최적화 보고서

- 작성일: 2026-12-11
- 브랜치: `feature/cpu-performance-optimization` (기준: `origin/dev` @ `6142ee4`)
- Baseline 커밋: `6142ee4` (Merge PR #5 — 1차 성능 최적화 Merge 상태)
- 실행 환경: Windows 11, Intel Core i5-1035G4 (4C/8T, 1.1–1.5GHz), RAM 8.3GB
- Python 3.13.7 / torch 2.14.0+cpu / ultralytics 8.4.231 / OpenCV 5.1.0 / NumPy 2.3.5 / Pillow 12.0.0
- GPU/CUDA/TensorRT 미사용 — CPU 전용

---

## 1. 기존 최적화 작업 요약 (유지 확인)

최신 `dev` 코드를 재확인한 결과 1차 최적화가 모두 반영되어 있음을 확인했다:

- `hud.py`: 스프라이트 캐시(`_sprite_cache`, LRU 512) + 부분 알파 합성 — 전체 프레임 BGR↔RGB 변환 제거
- `safety_alarm.py`/`camera_worker.py`: 화면 합성 캐시(`views_rev`), no_signal 캐시
- `events.py`: 단일 레코더 스레드 + FIFO 큐(maxsize 512) + 단일 카카오 워커
- `detectors/ppe.py`/`fire.py`: 박스 결과 NumPy 일괄 변환, `check_violation` 단일 순회
- `detectors/light.py`: `cv2.mean` 사용
- `kakao_notify.py`: 설정 mtime 캐시, Session 재사용, 쿨다운 원자성

이번 작업에서는 이 구조를 **그대로 유지**하고, CPU 전용 추가 최적화만 적용했다.

## 2. 실행 환경 분석

| 항목 | 값 |
|---|---|
| 물리/논리 코어 | 4 / 8 (HT) |
| torch intra-op 스레드 | 4 (기본값 = 물리 코어) |
| torch inter-op 스레드 | 4 |
| OpenCV 스레드 | ultralytics import 시 1로 제한됨 (`cv2.setNumThreads(0)` → 실효 1) |
| 추론 백엔드 | PyTorch CPU (`AutoBackend`, format=torch) |

스레드 구성: 카메라 워커 최대 2개(각각 YOLO predict) + 메인 루프 + 이벤트 레코더 + 카카오 워커 + 장부 워커. 카메라 2대 모드에서는 2개 predict가 동시에 torch 스레드 풀(4)을 공유한다.

## 3. YOLO 추론 경로 분석 (설치 버전 실측 근거)

ultralytics 8.4.231 `engine/model.py` `predict()`:

- **Predictor 재사용됨** — `self.predictor`가 최초 1회 생성되고 이후 호출은 `cfg`만 갱신 (`PREDICTOR_SETUP_KEYS` 변경 시에만 재생성). 매 호출 재생성이 아니다.
- **`@smart_inference_mode()`** — 추론에 `torch.inference_mode` 적용됨. `model.eval()`은 `setup_model`에서 1회.
- **워밍업 내장** — 첫 predict에서 `self.model.warmup(im)` 1회 실행 (`done_warmup`).
- 실측 분해 (`predictor.speed`): preprocess ≈1.5ms, inference ≈61~92ms, postprocess ≈0.5~0.8ms. **추론이 전체의 ~95%**이며 predict 호출 오버헤드는 측정되지 않을 수준.

결론: ultralytics가 이미 적용한 최적화(inference_mode, predictor 재사용, 워밍업)를 외부에서 중복 적용할 이득이 없고, Tensor 직접 추론/수동 NMS는 감지 결과 동치성 위험 대비 이득이 없어 **적용하지 않았다**.

## 4. CPU 스레드 자원 경합 분석 및 측정

측정 도구: `benchmarks/cpu_threads.py`(단일/동시/직렬 모드) + `cpu_threads_sweep.py`(설정별 서브프로세스 분리 실행). 스레드는 프로세스 전역이라 설정별 독립 프로세스에서 측정.

### 4.1 단독 추론 (single, iters=20, cv2=1)

| torch threads | PPE mean | fire mean |
|---|---|---|
| 1 | 140ms | 269ms |
| 2 | 195ms | 254ms |
| 4 | 94ms | 95ms |
| 8 | 88ms | 104ms |

→ 물리 코어 수(4) 이상에서 정체. 1~2 스레드는 명확히 느림.

### 4.2 동시 추론 (concurrent, 카메라 2대 모드, 10초 처리량)

| torch threads | PPE fps | fire fps | 합계 fps |
|---|---|---|---|
| 2 | 3.6 / 4.0 | 3.3 / 3.7 | 6.9 / 7.7 |
| 4 | 3.9 / 3.7 | 3.5 / 3.2 | 7.4 / 6.9 |
| 8 | 4.2 / 2.1 | 3.5 / 1.8 | 7.7 / 3.9 |

→ **스레드 수별 차이가 측정 편차 범위 내**(본 PC는 15W급 노트북 CPU라 변동이 큼). 8 스레드는 오히려 두 번째 측정에서 악화 — HT로 물리 코어를 초과 구독할 때 경합이 발생할 수 있음을.

### 4.3 직렬 추론 (serial, 카메라 1대 모드, PPE+fire 순차)

| torch threads | pair mean (ms) | min |
|---|---|---|
| 2 | 320 (이상치 포함) | 212 |
| 4 | 148 | 125 |
| 8 | 145 | 133 |

→ 4 이상에서 정체, 2는 불안정.

### 4.4 결론

- 기본값(torch=물리코어 4, inter-op=4, cv2=1)이 이 환경에서 **이미 적정** — 강제 변경 근거 없음.
- 노트북 등 코어 수가 다른 환경을 위해 **환경변수 기반 사용자 설정**을 제공한다(아래 5.1). 특정 CPU에 기본값을 강제하지 않는다.
- 측정 편차가 크므로(동일 설정 반복 시 ±30%) 미세한 차이는 성능 개선으로 주장하지 않는다.

## 5. 추가 최적화 내용

### 5.1 CPU 스레드 환경변수 설정 — `hardware.py`, `safety_alarm.py`, `config.py`

`config.py`에서 직접 설정 가능 (후속 작업에서 추가):

```python
CPU_THREADS = None        # torch intra-op. None=자동(기본값 유지), 정수=고정값
INTEROP_THREADS = None
CV2_THREADS = None
```

환경변수(`PBL_TORCH_THREADS` 등)도 그대로 지원되며 **우선순위는 환경변수 > config.py > 라이브러리 기본값**.
잘못된 값(문자열/0/음수/소수/코어 수 초과)은 경고 후 무시된다.

`safety_alarm.main()` 시작 시 1회 호출. 카메라 수·코어 수에 따라 사용자가 조정 가능:

```powershell
$env:PBL_TORCH_THREADS=2; python safety_alarm.py        # 저사양 노트북
$env:PBL_TORCH_THREADS=4; python safety_alarm.py 0 0   # 단일 카메라
```

- inter-op 스레드는 병렬 작업 시작 후 변경이 불가하므로 `RuntimeError` 시 경고만 출력.
- `cv2` 스레드: ultralytics가 import 시 사실상 1로 제한. 영상 처리량이 필요한 환경에서만 `PBL_CV2_THREADS`로 조정(기본 유지 권장 — OpenCV 다중스레드가 torch와 경합할 수 있음).

### 5.2 후처리 미세 최적화 — `detectors/ppe.py`, `detectors/fire.py`

박스별 `xyxy_np[i].tolist()` 반복 호출 → `xyxy_np.tolist()` 1회 후 인덱싱. 결과 동일(리스트 값 동일), 박스 수에 비례하던 Python 호출 제거. µs~수십µs 수준의 미세 개선 — 측정으로는 편차 이하이나 위험 없는 정리 차원에서 적용.

### 5.3 검토 후 적용하지 않은 항목

| 항목 | 검토 결과 |
|---|---|
| `channels_last=True` | 실측상 이득 불일치(한 차례 fire −26% → 재측정 ±0%, ppe 동일). 출력은 6프레임/74박스에서 bit-동일했으나 **측정 가능한 개선이 없어 미적용** |
| `torch.compile` (CPU) | 첫 컴파일 수 분 + 콜드스타트 비용, 위험 대비 이득 불명 → 후보로만 기록 |
| 직접 Tensor 추론/수동 NMS | ultralytics가 이미 inference_mode+predictor 재사용 적용, 오버헤드 ~0 → 부적합 |
| FP16/INT8 양자화 | CPU에서 FP16은 일반적으로 더 느리고, 양자화는 정확도 영향 → 범위 제외 |
| ONNX Runtime/OpenVINO/NCNN | 추가 의존성+모델 변환 필요, 현재 환경에서 미검증 → 후보로만 기록 (하단 8절) |
| `cv2.imshow` 스킵(화면 무변화 시) | HighGUI 재그리기 동작이 백엔드 의존이라 헤드리스 환경에서 검증 불가 → 미적용 |

## 6. 변경 파일

| 파일 | 변경 |
|---|---|
| `hardware.py` | `apply_cpu_settings()` 추가 |
| `safety_alarm.py` | `main()`에서 `apply_cpu_settings()` 호출 |
| `detectors/ppe.py` | `xyxy` 전체 `.tolist()` 1회 변환 |
| `detectors/fire.py` | 동일 |
| `benchmarks/cpu_threads.py` | 스레드 스윕 벤치마크 (신규) |
| `benchmarks/cpu_threads_sweep.py` | 스윕 드라이버 (신규) |
| `benchmarks/stress.py` | 장시간 안정성 테스트 (신규) |
| `tests/test_cpu_config.py` | 스레드 설정 테스트 4건 (신규) |
| `docs/CPU_OPTIMIZATION_REPORT.md`, `docs/CPU_VALIDATION_GUIDE.md` | 신규 |
| `docs/RASPBERRY_PI_VALIDATION.md`, `docs/OPTIMIZATION_REPORT.md` | 주요 환경이 PC CPU임을 명시하는 안내 추가 |

## 7. 성능 측정 결과 (B: dev@6142ee4 → C: 본 브랜치)

`benchmarks/results/cpu_baseline_*.json` vs `cpu_optimized_*.json`:

| 항목 | B mean | C mean | 비고 |
|---|---|---|---|
| yolo_ppe_predict | 108.9ms | 90.1ms | **측정 편차로 판단** — predict 경로 코드 미변경 |
| yolo_fire_predict | 95.6ms | 86.1ms | 상동 |
| pipeline_1cam_no_yolo | 10.6ms | 6.1ms | HUD 등 비추론 경로 — 이번 변경 없음, 편차 |
| hud_* / compose / jpeg 등 | — | — | 전부 편차 범위 (본 PC는 실행 간 ±30~50% 변동) |

- 이번 변경의 직접 효과는 `xyxy.tolist()` 호이스트(박스당 Python 호출 1→배치 1)와 스레드 설정 수단 제공이며, **µs~수십µs 수준으로 벤치마크 분해능 이하**.
- 스레드 스윕 실측(4.2절)이 이번 작업의 핵심 정량 결과: 기본값 유지가 최선에 가까움.
- 추론 시간 개선율: **측정 가능한 개선 없음(0%)** — 정직하게 기록한다. 다만 환경변수로 노트북별 최적 스레드 설정이 가능해짐.

### 스레드 스윕 원본 데이터

`benchmarks/results/cpu_threads_1796984562.json` + 재측정 로그(4.2절 표). cv2=4 조합은 fire predict 비정상 지연(최대 66분, 1회)이 관측되어 **cv2 다중스레드 사용을 권장하지 않는다**.

## 8. CPU 추론 백엔드 비교 (검토만, 미적용)

| 백엔드 | 추가 의존성 | 모델 변환 | 예상 이득 | 판단 |
|---|---|---|---|---|
| PyTorch CPU (현재) | 없음 | 불필요 | 기준 | 유지 |
| ONNX Runtime CPU | onnxruntime | 필요 (export) | 중간 (~10-30% 사례) | 후보 — 변환 후 동치성 검증 필요 |
| OpenVINO CPU | openvino | 필요 | 모델에 따라 큼 | 후보 — Intel CPU에서 유망, 변환 검증 필요 |
| NCNN | ncnn | 필요 (`yolo export`) | Pi에서 검증됨, PC는 미측정 | 기존 `find_model`이 자동 선택 — 변환본 배치 시 자동 사용 |
| PyTorch 스레드 최적화 | 없음 | 불필요 | 환경 의존 | 환경변수로 제공 완료 |

적용 시 반드시 동일 입력에서 탐지 수/클래스/conf/박스 좌표 동치성 테스트(`tests/` 패턴 참조)를 통과해야 한다. INT8 양자화는 정확도 영향으로 별도 검토.

## 9. 이벤트/비동기 시스템 재검증

- 큐 포화: `put()` 블로킹 역압 — 경보 폐기 없음. 큐 원소는 view 배열(~1MB) 참조를 포함하므로 이론상 최대 ~512MB까지 증가 가능하나, 이벤트 발생률(ON/OFF 전환+10초 SNAP)상 실제로 도달 불가에 가까움.
- 순서: 레코더 단일 스레드 FIFO → CSV/장부/카카오 제출 순서 = 이벤트 순서.
- 종료: `shutdown()`이 sentinel 후 `join` → 미처리 이벤트 유실 없음. 카카오 워커 `shutdown(wait=True)`.
- 오류: `_process_event` 예외는 로깅 후 계속 — 한 이벤트 실패가 큐를 막지 않음.
- 해시체인: `ledger_hook.record`는 기존 단일 워커 그대로 — 순서 변경 없음.

## 10. 회귀 테스트 결과

- `python -m pytest tests -q` → **77 passed** (기존 73 + `test_cpu_config.py` 4)
- `demo_tamper.py` 해시체인 위변조 시연 정상 (1차 작업에서 검증, ledger 코드 미변경)
- 추론 결과 동치성: `channels_last` 비교 과정에서 동일 입력 대비 탐지 수/클래스/conf/박스가 실측 일치함을 확인(채택하지 않았으므로 적용 없음). `xyxy.tolist()` 변경은 값 동일.

## 11. 장시간 실행 안정성

`benchmarks/stress.py --minutes 10` 실행 (`benchmarks/results/stress_1796986489.json`):

- 총 83,268회 파이프라인 반복 (HUD 2종 + 조도 + 합성 + 이벤트 큐 투입, 추론 제외)
- RSS: 239MB(초기, import/워밍업 포함) → 48.7MB — **증가 없음**(Windows 작업 집합 트리밍으로 감소; 메모리 누수 징후 없음)
- 스레드 수: 9~12 사이 안정
- 스프라이트 캐시: 512 상한 도달 후 유지 (LRU eviction 정상)
- 레코더 큐: 0 유지 — 적체 없음

## 12. 미검증 항목

- 실제 웹캠 1대/2대 구동, `cv2.imshow` GUI 루프, CAM 전환/Failover 실기 동작
- 실제 카카오톡 전송, GPIO 릴레이(Pi 전용)
- 시연용 노트북 사양 미확정 — 스레드 권장값은 사용 장비에서 `cpu_threads_sweep`으로 재측정 필요
- `torch.compile`, ONNX/OpenVINO/NCNN 백엔드 전환
- 카메라 프레임 폐기 정책, `CAP_PROP_BUFFERSIZE`

## 13. 남아 있는 문제점

- YOLO CPU 추론(~60~95ms/프레임)이 전체 지연의 ~95% — 소프트웨어 경로 최적화 여지는 사실상 소진. 실질적 개선은 백엔드 전환(ONNX/OpenVINO) 또는 입력 해상도/스킵 정책(정확도 트레이드오프, 별도 결정 필요)뿐.
- 본 PC 측정 편차가 커서(±30~50%) 소규모 최적화 효과 검증이 어렵다 — 시연 장비에서 재측정 필요.
- `events_q`(카메라→메인)는 무제한 큐 — 이벤트 발생률상 문제없으나 상한 검토 여지.
- `violations/`·`ledger.db` 증가 관리 정책 없음(기존과 동일).

## 14. 개인 추가 개발 기여

- 최신 dev 기준 재분석 및 기존 최적화 반영 확인
- ultralytics 8.4.231 predictor 재사용/inference_mode/워밍업 실구현 확인
- CPU 스레드 스윕 벤치마크 인프라(`cpu_threads.py`, `cpu_threads_sweep.py`) 구축 및 단일/동시/직렬 3모드 측정
- `apply_cpu_settings()` 환경변수 기반 스레드 설정 기능 추가 (기본값 불변)
- 후처리 `tolist` 배치 변환, 스레드 설정 회귀 테스트 4건
- 장시간 안정성 스트레스 테스트(`stress.py`) 작성
- 본 문서 및 `CPU_VALIDATION_GUIDE.md`, 기존 문서 환경 안내 수정
