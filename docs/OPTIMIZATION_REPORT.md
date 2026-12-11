# PBL-Vision 성능 최적화 보고서

- 작성일: 2026-12-10
- 대상: GitHub `dev` 브랜치 스냅샷 (ZIP, `.git` 없음)
- 원본 백업: `orig_backup/` (변경 전 전체 소스 사본 — `diff -r orig_backup .`로 비교 가능)
- 측정 환경: Windows 11 + WSL, Python 3.13.7, CPU 전용 torch 2.14.0, ultralytics 8.4.231, OpenCV 5.1.0
- **주의: 아래 모든 성능 수치는 작업용 PC(CPU)에서의 측정값이다. 라즈베리파이 실측값이 아니며 Pi에서는 절대값이 다르고 경향만 참고해야 한다.**
- 후속 작업: 주요 실행 환경이 PC/노트북 CPU로 확정되어 CPU 전용 추가 최적화는 `docs/CPU_OPTIMIZATION_REPORT.md`를 참조.

---

## 1. 프로젝트 개요

웹캠 1~2대로 작업장 안전을 감시하는 시스템. 카메라별 독립 스레드(`CameraWorker`)에서 YOLO 객체 탐지(PPE 안전모·조끼 / fire·smoke)와 조도 측정을 수행하고, 연속 프레임 디바운스(`Alarm`)로 경보 ON/OFF를 판단한다. 경보 발생 시 JPEG 스냅샷·CSV·SQLite 해시체인 장부·카카오톡 알림·GPIO 릴레이를 동작시키며, 카메라 장애 시 Failover로 감지기를 다른 카메라에 입양/반환한다.

## 2. 기존 시스템 아키텍처 (변경 전)

```
CameraWorker(camN) 스레드
  cap.read() → detector(frame, fps) → model.predict → 후처리 → Alarm.update → hud.draw/draw_env
  → views 갱신 + events_q.put((alarm,event,view))

메인 스레드 루프 (약 60fps 목표, waitKey(15))
  events_q drain → handle_event() ── 동기 수행 ──▶ JPEG imencode + 파일쓰기 + CSV flush
                                              └─▶ ledger_hook.record (백그라운드)
                                              └─▶ notify → 스레드마다 kakao_notify.send_alert
  릴레이 상태 갱신 → Failover.tick → views 수집 → side_by_side(resize+hconcat)
  → (전환 모드) switch_hint → imshow → waitKey
```

## 3. 기존 코드의 문제점 (측정/코드 근거)

| # | 문제 | 근거 | 영향 |
|---|---|---|---|
| P1 | 한글 HUD가 매 프레임 전체 프레임을 BGR→RGB→PIL→RGB→BGR로 2회 변환 | `hud.py` 구 `render()` | 프레임당 약 1.8MB×2 복사 + PIL 객체 생성. 측정: `hud_draw` 5.9ms, `hud_draw_env` 3.9ms |
| P2 | 경보 이벤트 처리(JPEG 인코딩+파일 쓰기+CSV)가 메인 루프에서 동기 실행 | `events.py` 구 `handle_event`, `safety_alarm.py` | 이벤트당 약 3.7ms 블로킹 → 릴레이 갱신·화면 출력 지연 |
| P3 | 카카오 알림이 이벤트마다 새 스레드 생성 + 실패해도 쿨다운 소비 + me 실패 시 friends 미시도 | `events.py` 구 `notify`, `kakao_notify.py` 구 `send_alert` | 스레드 남발, 알림 유실 가능 |
| P4 | 카메라 끊김 동안 `no_signal` 화면을 매 반복 재생성, 합성(hconcat)도 매번 재실행 | `camera_worker.py`, `safety_alarm.py` | 끊김 지속 시 초당 ~10회 불필요한 렌더링/합성 |
| P5 | 박스별 Tensor→Python 반복 변환 (`xyxy.tolist()` 등 박스당 수 회) | `ppe.py`, `fire.py` | 박스 수에 비례하는 오버헤드 (소규모) |
| P6 | `check_violation`의 4회 순회 리스트 컴프리헨션 | `ppe.py` | µs급, 미미 |
| P7 | `np.mean` 대신 `cv2.mean` 가능 (동일 값 확인) | `light.py` | 소폭 |
| P8 | `load_config()`가 알림마다 디스크 읽기, `requests.post`마다 새 연결 | `kakao_notify.py` | 알림 지연/리소스 낭비 (소규모) |
| P9 | `requirements.txt`에 `pillow`/`numpy` 미명시 | requirements.txt | 재현성 취약 |

## 4. 성능 병목 원인 분석

- **지배적 병목은 YOLO 추론**: `model.predict` 1회 ≈ 75~95ms(본 PC CPU). 프레임당 총지연의 90% 이상. 단, 이번 작업 범위(소프트웨어/로직 최적화, 모델·해상도·주기 변경 금지)에서는 추론 경로를 유지했으므로 **HUD/후처리/이벤트 경로만 개선**했다.
- **2차 병목은 HUD 렌더링**: PIL 전체 프레임 변환 방식. `pipeline_1cam_no_yolo`(추론 제외 파이프라인) 기준 10.0ms 중 HUD가 절반 이상.
- **3차 병목은 이벤트 동기 I/O**: 드물게 발생하지만 발생 순간 메인 루프가 수 ms 멈춤.

## 5. 개선된 시스템 구조

### 5.1 HUD 텍스트 스프라이트 캐시 (`hud.py`)

기존: 텍스트 N개 → PIL 이미지(전체 프레임 크기) 생성 → BGR→RGB 변환 → PIL 렌더 → RGB→BGR 변환.
개선: 문자열별로 **한 번만** 투명 타일(RGBA)에 PIL 렌더링해 캐시(LRU, 최대 512)하고, 매 프레임 해당 위치에만 알파 합성. 앵커(anchor) 위치 계산은 `textbbox`로 정확히 재현해 기존과 동일한 위치에 그린다. 합성은 채널 독립 선형 혼합이므로 BGR에서 직접 수행해도 결과 동일(실측 최대 채널 차 ≤4, 0.1% 미만 픽셀).

### 5.2 이벤트 비동기 레코더 (`events.py`)

```mermaid
flowchart LR
  subgraph before["변경 전"]
    M1[메인 루프] -->|handle_event 동기| J1[JPEG인코딩+파일+CSV]
    J1 --> L1[ledger_hook]
    J1 --> N1[notify: 스레드 생성]
  end
  subgraph after["변경 후"]
    M2[메인 루프] -->|큐 투입 0.001ms| Q[(레코더 큐 maxsize=512)]
    Q --> R[레코더 스레드 단일]
    R --> J2[JPEG인코딩+파일+CSV]
    J2 --> L2[ledger_hook 단일워커]
    J2 --> NP[카카오 단일 워커]
  end
```

- `handle_event()`는 `(alarm, event, view, event_time, reasons 스냅샷)`을 큐에 넣기만 함 → 메인 루프 블로킹 제거.
- 레코더 스레드 1개가 FIFO 처리 → CSV/장부 순서 = 이벤트 순서 보존.
- 큐 상한 512 + `put()` 블로킹 → 무제한 증가 방지, 경보 폐기 없음(역압).
- `shutdown()`이 sentinel로 큐를 비운 뒤 종료 → 종료 시 이벤트 유실 없음.
- 카카오는 `ThreadPoolExecutor(max_workers=1)`로 직렬화 → 이벤트당 스레드 생성 제거, 전송 순서 보장.

### 5.3 화면 합성 캐시 (`safety_alarm.py`, `camera_worker.py`)

- `CameraWorker.views_rev`: `set_views` 호출마다 증가. 동일 객체(캐시된 no_signal)면 증가시키지 않음.
- 메인 루프: `(worker.id, views_rev)` + 전환 상태를 키로 합성 결과를 캐시 → 카메라 끊김·전환 대기 등 **화면이 그대로인 동안** resize+hconcat+switch_hint 생략.
- `no_signal` 화면을 워커별로 캐시 → 끊김 동안 초당 ~10회의 640×480 렌더링 제거.
- `switch_hint`의 불필요한 `img.copy()` 제거(호출자가 매번 새 합성 버퍼를 넘김).

### 5.4 카카오 알림 안정성 (`kakao_notify.py`)

- `load_config()`: (mtime, size) 키 캐시 → 알림당 다회 디스크 읽기 제거, 파일 변경 시 자동 재로드.
- `requests.Session` 스레드별 재사용 → keep-alive 연결 재사용.
- 쿨다운: `_alert_lock`으로 검사~표시를 원자화(동시 중복 전송 방지). **전송 시도 시점에 표시하고, 전 채널 실패 시에만 되돌림** → 실패해도 다음 이벤트에서 재시도, 부분 성공은 배달로 간주.
- `send_to_me`/`send_to_friends` 독립 try → 한쪽 실패가 다른 쪽을 건너뛰지 않음.

### 5.5 후처리/조도

- `ppe.py`/`fire.py`: 박스별 텐서 순회 → `cls/conf/xyxy`를 numpy로 일괄 변환 후 루프 (GPU→CPU 동기화·슬라이스 오버헤드 절감). 클래스 이름 테이블 `self._names` 캐시.
- `check_violation`: 4회 리스트 컴프리헨션 → 단일 순회 분류 (결과 동일, `sorted(set())` dedup 유지).
- `light.py`: `np.mean` → `cv2.mean` (200개 랜덤 프레임에서 최대 차이 1.4e-14 확인 후 적용 — 판정 결과 동일).

## 6. 변경 파일 및 함수

| 파일 | 변경 함수/부분 | 내용 |
|---|---|---|
| `hud.py` | `_font`, `_get_sprite`, `_render_sprite`, `_blit_text`, `_Text.render`, `_text_width`, `switch_hint` | 스프라이트 캐시 텍스트 렌더링, 폰트/폭 캐시, 불필요 복사 제거 |
| `events.py` | `start_recorder`, `handle_event`, `_recorder_loop`, `_process_event`, `shutdown`, `notify`, `save_snapshot`(인자 추가) | 비동기 레코더 + 단일 알림 워커 + 이벤트 시점 스냅샷 |
| `safety_alarm.py` | `main()` | `start_recorder` 호출, 합성 캐시, 종료 시 이벤트 drain |
| `camera_worker.py` | `set_views`, `_no_signal`, `_apply_ops`, `__init__` | views_rev, no_signal 캐시 |
| `kakao_notify.py` | `load_config`, `_session`, `send_alert` | 설정 캐시, 세션 재사용, 쿨다운/부분성공/독립채널 |
| `detectors/ppe.py` | `check_violation`, `PPEDetector.__init__/__call__` | 단일 순회, 일괄 텐서 변환 |
| `detectors/fire.py` | `FireModel.__init__/detect` | 일괄 텐서 변환, 이름 캐시 |
| `detectors/light.py` | `LightMeter.check` | `cv2.mean` |
| `requirements.txt` | - | `pillow`, `numpy` 명시 |

변경하지 않은 파일: `alarm.py`, `config.py`, `detectors/env.py`, `hardware.py`, `ledger.py`, `ledger_hook.py`, `demo_tamper.py`, `training/`.

## 7. 변경 전/후 핵심 코드

### 7.1 HUD 텍스트 렌더링

변경 전 (`hud.py` 구 `render`):
```python
pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
draw = ImageDraw.Draw(pil)
for text, xy, size, color, bold, anchor in self.items:
    draw.text(xy, text, font=_font(size, bold), fill=color[::-1], anchor=anchor)
return cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)
```

변경 후:
```python
for text, xy, size, color, bold, anchor in self.items:
    _blit_text(img, _get_sprite(text, size, color, bold, anchor), *xy)
return img
```

### 7.2 이벤트 처리

변경 전: `handle_event`가 `save_snapshot`(imencode+write+CSV flush)과 `notify`(스레드 생성)를 메인 루프에서 동기 실행.
변경 후: `handle_event`는 큐 `put`만 수행(측정 0.001ms). `_recorder_loop`가 FIFO로 `_process_event` 수행.

## 8. 시간 복잡도/연산량 비교

- HUD 텍스트: 기존 O(프레임 전체 픽셀 × 2회 변환 + PIL 래스터 전체) → 개선 O(Σ 텍스트 타일 픽셀) + 캐시 히트 시 순수 합성. 텍스트 수·크기와 무관하게 전체 프레임 변환 제거.
- 박스 후처리: 기존 O(B)회 개별 텐서 연산(B=박스 수, 박스당 ~4회 `.tolist()`/`float()`/`int()`) → O(1)회 벌크 변환 + O(B) numpy 순회.
- 이벤트 경로: 메인 루프 점유 O(JPEG+I/O) → O(큐 put). 실제 작업은 백그라운드 스레드에서 동일 비용.
- 메모리 복사: HUD당 프레임당 최대 3회 전 변환 → 텍스트 영역 부분 합성만. `switch_hint` 전체 복사 1회 제거. `no_signal` 반복 할당 제거.

## 9. 실제 성능 측정 결과 (본 PC, CPU)

`benchmarks/results/comparison_baseline_vs_optimized.csv` 참조. 평균값 기준:

| 벤치마크 | Before (ms) | After (ms) | 개선율 | 비고 |
|---|---|---|---|---|
| hud_draw | 5.889 | 3.531 | **40.0%** | mock |
| hud_draw_alarm | 7.894 | 5.631 | **28.7%** | mock |
| hud_draw_many_dets | 8.682 | 5.318 | **38.8%** | mock |
| hud_draw_env | 3.853 | 1.908 | **50.5%** | mock |
| hud_draw_env_alarm | 5.252 | 3.793 | **27.8%** | mock |
| hud_no_signal | 2.888 | 1.625 | **43.7%** | mock |
| hud_switch_hint | 1.757 | 0.196 | **88.9%** | mock |
| compose_2cam | 0.725 | 0.633 | 12.8% | 측정 편차 수준 |
| pipeline_1cam_no_yolo | 10.029 | 5.455 | **45.6%** | 추론 제외 종합 |
| light_check | 0.102 | 0.081 | 20.5% | mock |
| handle_event_enqueue | 3.701 | 0.001 | 큐 투입만 | 실제 작업은 recorder_process_item ≈5.9ms(백그라운드) |
| yolo_ppe_predict | 94.884 | 75.926 | 20.0% | **실행 간 편차로 추정 — 코드 경로 동일** |
| yolo_fire_predict | 94.551 | 85.333 | 9.7% | 상동 |

- `check_violation`, `jpeg_*`, `save_snapshot`, `alarm_update`는 코드 변경 없음 또는 측정 편차 범위(±수 %).
- YOLO predict는 이번 변경에서 건드리지 않았으므로 수치 차이는 시스템 부하 편차이며 **개선으로 주장하지 않는다**.
- `handle_event` 3.7ms→0.001ms는 "메인 루프 점유 시간" 기준 개선. 실제 JPEG/CSV/장부 작업은 `recorder_process_item`(약 5.9ms, 백그라운드)에서 수행되며 총 작업량은 동일 — **UI 블로킹 제거가 효과**.

## 10. 기존 기능 유지 여부

- pytest 73개 전항목 통과 (`tests/`). 카메라/GPIO/카카오 실연동 부분은 Mock/가상 입력으로 검증.
- `demo_tamper.py` 실행 결과 "시연 결과가 예상과 같습니다" — 해시체인 위변조 탐지 정상.
- HUD 픽셀 비교: `orig_backup/hud.py` vs 개선본, 동일 입력에 최대 채널 차 ≤4, 차이 픽셀 비율 <0.1% (안티앨리어싱 반올림 차이 범위).
- `check_violation` 18개 케이스, `Alarm` 상태기계, `LightMeter` 밝기/EMA/임계값, `side_by_side`, CameraWorker/Failover 상태기계, 카카오 쿨다운/부분성공/동시성, 장부 record/verify/anchor — 모두 회귀 테스트로 검증.
- **미검증(하드웨어 필요)**: 실제 웹캠 구동, `cv2.imshow` GUI 루프, GPIO `pinctrl`, 실제 카카오 API, NCNN 모델 로딩, Pi CPU에서의 절대 성능.

## 11. 회귀 테스트 결과

`python -m pytest tests -q` → **73 passed** (baseline 작성 시점 3개는 개선 예정 동작을 요구하는 테스트로 실패 → 구현 후 전부 통과).

## 12. 남아 있는 문제점 / 후속 후보

1. **YOLO 추론이 전체 지연의 ~90%** — 모델 경량화·NCNN·imgsz·프레임 스킵은 Pi 실측 후 별도 결정 (본 작업 범위 밖).
2. `ppe_n` NCNN 변환본 부재 — Pi에서 `yolo export` 필요 (README 안내 있음).
3. 단일 카메라 모드의 PPE/ENV 직렬 추론 — 2-phase 분리는 구조 변경이 커서 미적용. Pi 실측으로 필요성 확인 후 검토.
4. `events_q`(카메라→메인)는 무제한 큐 — 이벤트 발생률이 프레임 제한이라 실질적 문제 없으나, 향후 상한 검토 가능.
5. 카메라 해상도/`CAP_PROP_BUFFERSIZE` 미설정 — 하드웨어 확인 후 적용.
6. `violations/`·`ledger.db` 저장 공간 증가 관리 — 증빙 보존 정책과 별도 논의 필요.
7. `Alarm` 디바운스는 프레임 수 기준 — 최적화 후 FPS가 달라지면 ON/OFF까지의 **시간**이 변함. Pi에서 경보 지연 시간을 실측 확인 필요.

## 13. 개인 개발 기여 내용

- 전체 코드 정독 및 병목 분석, 원본 백업 체계 구축
- `benchmarks/` 하니스(20종 측정 + baseline/optimized 비교 자동화) 구축
- `tests/` 회귀 스위트 73건 작성 (Mock 기반, 하드웨어 불필요)
- HUD 스프라이트 캐시 렌더러 설계·구현 (전체 프레임 변환 제거)
- 이벤트 비동기 레코더 설계·구현 (순서/유실/종료 조건 충족)
- 화면 합성 캐시 + no_signal 캐시 + views_rev 버전 관리
- 카카오 알림 쿨다운/부분성공/설정캐시/세션 재사용 개선
- 후처리 일괄 변환, `check_violation` 단일 순회, `cv2.mean` 동치 검증 후 적용
- `requirements.txt` 의존성 명시
- 본 문서 및 BENCHMARK_GUIDE/RASPBERRY_PI_VALIDATION/CHANGELOG 작성
