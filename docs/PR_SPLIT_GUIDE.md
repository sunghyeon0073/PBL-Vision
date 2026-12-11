# PR 분리 가이드

현재 `feature/cpu-performance-optimization` 브랜치의 변경을 두 개의 PR로 나누기 위한 안내.
실제 브랜치 분리/커밋은 사용자가 직접 진행한다.

## PR 1 — 실행 코드 및 CPU 추론 최적화

실행에 필요한 코드 변경 + 기능 테스트.

| 파일 | 내용 |
|---|---|
| `config.py` | `INFERENCE_BACKEND`, `CPU_THREADS`, `INTEROP_THREADS`, `CV2_THREADS` 추가 |
| `hardware.py` | `HAS_OPENVINO`, `_openvino_dir`, `find_model` 백엔드 선택, `fallback_model`, `load_yolo`, `apply_cpu_settings` config/검증 로직 |
| `safety_alarm.py` | `apply_cpu_settings()` 호출 |
| `detectors/ppe.py` | `load_yolo` 사용, `xyxy.tolist()` 배치, init 워밍업 predict |
| `detectors/fire.py` | `load_yolo` 사용 + 로딩 실패 시 비활성, `xyxy.tolist()` 배치, init 워밍업 predict |
| `requirements-openvino.txt` | 선택적 OpenVINO 의존성 |
| `tools/export_openvino.py` | 모델 변환 스크립트 |
| `.gitignore` | `*_openvino_model/` 제외 |
| `tests/test_backend.py` | 백엔드 선택/폴백/스레드 설정 테스트 (19건) |
| `tests/test_cpu_config.py` | 스레드 설정 테스트 (4건) |

독립 검증: `pytest tests/test_backend.py tests/test_cpu_config.py` — OpenVINO 미설치 환경에서도 통과해야 한다(모두 Mock/파일시스템 기반).

## PR 2 — 성능 검증 도구 및 기술 문서 (PR 1에 의존)

측정 도구와 문서. PR 1이 머지된 뒤 올리는 것을 권장.

| 파일 | 내용 |
|---|---|
| `benchmarks/cpu_threads.py` | 스레드 스윕 벤치마크 (backend 인자 포함) |
| `benchmarks/cpu_threads_sweep.py` | 스윕 드라이버 |
| `benchmarks/compare_backends.py` | torch vs openvino 교차 측정 |
| `benchmarks/backend_equiv.py` | 탐지 결과 동치성 검증 |
| `benchmarks/stress.py` | 비추론 경로 장시간 안정성 |
| `benchmarks/longrun_infer.py` | 실제 추론 장시간 안정성 |
| `benchmarks/assets/` | 동치성 검증용 테스트 이미지 2장 |
| `benchmarks/results/*.csv` | 최종 비교 CSV (중간 JSON은 커밋 제외 권장) |
| `docs/CPU_OPTIMIZATION_REPORT.md` | 2차 CPU 최적화 보고서 |
| `docs/CPU_VALIDATION_GUIDE.md` | PC/노트북 검증 가이드 |
| `docs/OPENVINO_OPTIMIZATION_REPORT.md` | OpenVINO 적용 보고서 |
| `docs/OPENVINO_INSTALL_GUIDE.md` | 설치/변환/백엔드 선택 가이드 |
| `docs/PR_SPLIT_GUIDE.md` | 본 문서 |
| `docs/BENCHMARK_GUIDE.md` | 벤치마크 항목 추가분 |
| `docs/OPTIMIZATION_REPORT.md`, `docs/RASPBERRY_PI_VALIDATION.md` | 환경 안내 1줄 수정 |
| `README.md` | CPU 실행/OpenVINO 선택 설치 섹션 |

## 분리 방법 예시 (참고용, 실행은 사용자가 수행)

```powershell
# PR 1 브랜치에서 PR 1 파일만 스테이징하여 커밋
# PR 2는 PR 1 브랜치 위에 나머지 파일을 커밋
```

주의: `benchmarks/results/`의 대용량 JSON은 로컬 보존, 최종 CSV만 커밋 후보.
`ppe_n_openvino_model/`, `fire_n_openvino_model/`는 gitignore로 이미 제외됨.
