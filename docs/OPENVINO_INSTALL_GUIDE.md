# OpenVINO 설치 및 모델 변환 가이드

OpenVINO는 **선택적** 기능이다. 설치하지 않아도 기존 PyTorch `.pt` 모델로 정상 동작한다.

## 1. 설치 (프로젝트 venv에만)

```powershell
cd PBL-Vision
.\venv\Scripts\Activate.ps1
pip install -r requirements-openvino.txt
```

- 검증 버전: `openvino 2026.5.1` (파일에는 `openvino>=2024.0.0`으로 기재)
- 시스템 전역 설치 불필요 — venv 안에만 설치된다.
- ultralytics 8.4.231의 OpenVINO 백엔드 요구사항: `openvino>=2024.0.0`

## 2. 모델 변환 (FP32, 팀원 재현용)

```powershell
python tools/export_openvino.py          # ppe_n + fire_n 모두
python tools/export_openvino.py ppe_n    # 한 모델만
```

- 원본 `.pt`는 수정하지 않는다. 결과는 `<stem>_openvino_model/` 디렉터리.
- 입력 크기는 `config.py`의 `IMGSZ`(640)와 동일하게 유지된다.
- INT8/FP16 양자화는 적용하지 않는다.
- 이미 변환본이 있으면 건너뛴다(재변환하려면 폴더 삭제).
- 변환 후 `.xml`/`.bin` 존재 여부와 YOLO 로딩까지 검증하고, 원본 sha256을 출력한다.

## 3. 백엔드 선택

`config.py`:

```python
INFERENCE_BACKEND = "auto"   # "auto" | "pytorch" | "openvino" | "ncnn"
```

| 값 | 동작 |
|---|---|
| `auto` | NCNN(설치+모델 있음) > PyTorch `.pt`. **OpenVINO는 자동 선택하지 않는다**(정확도 검증 전) |
| `pytorch` | `ppe_n.pt`/`fire_n.pt`만 사용 |
| `openvino` | `*_openvino_model` 사용. 패키지/변환본 없으면 `.pt`로 자동 Fallback + 콘솔 안내 |
| `ncnn` | `*_ncnn_model` 사용(Pi). 없으면 `.pt` Fallback |

모델 로딩 자체가 실패하면(손상 파일 등) 같은 이름의 `.pt`로 한 번 더 시도한다(`hardware.load_yolo`).
화재 모델은 로딩 실패 시에도 조도 감지는 계속 동작한다(`enabled=False`).

## 4. CPU 스레드 설정

```python
CPU_THREADS = None        # torch intra-op. None=자동(기본값), 정수=고정
INTEROP_THREADS = None
CV2_THREADS = None
```

- 우선순위: **환경변수(`PBL_TORCH_THREADS` 등) > config.py > 라이브러리 기본값**
- 잘못된 값(문자열/0/음수/소수/코어 수 초과)은 경고 후 무시된다.
- **OpenVINO는 자체 스레드 풀을 쓰므로 `torch.set_num_threads`가 적용되지 않는다.**
  OpenVINO는 `PERFORMANCE_HINT=LATENCY`, Windows에서는 `INFERENCE_PRECISION_HINT=f32`로 컴파일된다
  (ultralytics `nn/backends/openvino.py` 구현 기준). 스레드 수 조정 API는 ultralytics가 노출하지 않아
  현재는 OpenVINO 기본 스레드 설정을 사용한다.

## 5. 변환 모델 관리 정책

- `*_openvino_model/`은 `.gitignore`에 등록 — **팀이 저장소 포함 여부를 결정하기 전까지 로컬 생성물**.
- 각자 `tools/export_openvino.py`로 변환하면 원본 모델 버전과 변환본 버전 불일치 위험을 줄일 수 있다.
- `fire_n_ncnn_model/`은 기존 정책대로 저장소에 포함된다(이번 변경과 무관).

## 6. 벤치마크/검증 명령어

```powershell
python -m benchmarks.compare_backends --tag backend_cmp   # torch vs openvino 교차 측정
python -m benchmarks.backend_equiv                          # 탐지 결과 동치성
python -m benchmarks.longrun_infer --backend openvino --seconds 600
python -m pytest tests -q
```
