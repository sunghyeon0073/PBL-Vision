# 라즈베리파이 검증 절차 (선택적 호환 환경)

> 참고: 프로젝트의 주요 실행 환경은 일반 PC/노트북의 CPU 추론이다
> (`docs/CPU_VALIDATION_GUIDE.md` 참조). 라즈베리파이는 선택적 호환 환경으로 유지한다.

목표: 작업용 PC에서 측정한 소프트웨어 최적화 효과가 Pi에서도 유지되는지,
그리고 Pi 고유 항목(NCNN, 릴레이, 카메라)을 포함해 기존 기능이 깨지지 않았는지 확인한다.

## 0. 준비

```bash
cd ~ && git clone <repo> PBL-Vision-optimized   # 또는 최적화 브랜치
cd PBL-Vision-optimized
python3 -m venv venv && source venv/bin/activate
pip install -r requirements-pi.txt
sudo apt install fonts-nanum   # 한글 HUD용
```

비교 기준(기존 코드)이 필요하면 `orig_backup/`을 별도 폴더에 풀거나 dev 브랜치를 함께 클론한다.

## 1. 모델 확인

```bash
ls ppe_n.pt fire_n.pt fire_n_ncnn_model/
python -c "import ncnn"   # ncnn 설치 확인 → *_ncnn_model 우선 사용됨
```

- `ppe_n`은 NCNN 변환본이 없으므로 torch 경로로 추론된다. 필요하면:
  `yolo export model=ppe_n.pt format=ncnn imgsz=640`
- `find_model()`이 `*_ncnn_model/`을 우선 선택하는지 로그로 확인.

## 2. 기능 회귀 체크리스트

| 항목 | 확인 방법 | 기대 |
|---|---|---|
| 카메라 2대 동시 감시 | `python safety_alarm.py` | 두 화면이 나란히 표시, 각자 FPS 표시 |
| 카메라 1대 모드 | `python safety_alarm.py 0 0` | 한 화면에 PPE+ENV 모두 표시 |
| PPE 감지 | 안전모/조끼 착용·미착용 테스트 | 기존과 동일한 판정 (임계값 미변경) |
| 화재 감지 | 라이터/불꽃 테스트 | FIRE 경보 ON |
| 조도 감지 | 조명 끄기 | LIGHT 경보 ON (DARK_LEVEL=60 유지) |
| 경보 디바운스 | 순간 가림 등 | ON 5/3프레임, OFF 15/30프레임 동작 |
| 릴레이 | 경보 발생 시 경광등 | GPIO17 동작 (`pinctrl` 수동 확인) |
| 스냅샷/CSV | 경보 후 `violations/` | 사진+`log.csv` 기록, 형식 동일 |
| 카카오 알림 | `python kakao_notify.py test` | 메시지/사진 전송 |
| 해시 장부 | `python ledger.py verify` | 검증 통과, `verify --anchor` 동작 |
| Failover | 카메라 하나 뽑기 | 전환 모드 진입 → 재연결 시 자동 복귀 |
| 재연결 | 카메라 뽑았다 꽂기 | NO SIGNAL → 자동 재연결 |
| HUD 한글 | 화면 확인 | 한글 텍스트 정상 표시 |

## 3. 성능 비교 측정

Pi에서 동일 조건으로 before/after를 측정한다.

```bash
# 최적화 코드
python -m benchmarks.run_benchmarks --tag pi_optimized
# 기존 코드 (orig_backup를 별도 venv/경로에 두거나 git worktree)
python -m benchmarks.run_benchmarks --tag pi_baseline
python -m benchmarks.compare pi_baseline pi_optimized
```

주의:
- `yolo_*` 벤치마크는 Pi에서 매우 느릴 수 있음 — `--iters`를 줄여 실행 가능.
- HUD/합성/후처리/이벤트 벤치마크는 모델 없이도 대부분 실행됨 (`--only hud,compose,light,check,save_snapshot,handle_event,recorder,pipeline`).

## 4. Pi 고유 관측 포인트

- **HUD ms 표시값**: 화면 좌상단 `NN ms`가 최적화 전보다 낮아지는지 — HUD 개선 효과의 직접 지표.
- **FPS 표시값**: 추론 지배 환경에서는 큰 차이가 없을 수 있음 — HUD/이벤트 개선은 프레임 드롭 감소로 나타남.
- **경보 지연 시간**: `Alarm`은 프레임 수 기준 — 처리 FPS가 달라지면 ON/OFF까지의 실제 시간이 변함. PPE ON(5프레임)이 기존 대비 몇 초인지 스톱워치로 기록.
- **이벤트 시 화면 끊김**: 경보 발생 순간 imshow 지연이 줄었는지 체감/로깅으로 확인.
- **메모리**: `free -m`으로 장시간 실행 시 RSS 추이 — 스프라이트 캐시(최대 512개 소형 타일)와 레코더 큐(최대 512 이벤트)가 상한을 가지므로 증가가 없어야 함.
- **NCNN vs torch**: `fire_n`은 ncnn 사용, `ppe_n`은 torch — 두 모델의 ms를 각각 기록해 NCNN 변환 필요성을 판단.

## 5. 판정 기준

- 기능 회귀 0건, `ledger.py verify` 통과, 카카오/릴레이 정상 → 소프트웨어 최적화 합격.
- Pi에서 HUD ms가 PC 대비 개선율과 유사하게 감소 → HUD 최적화 효과 확인.
- 경보 ON/OFF 지연 시간이 허용 범위인지 팀과 협의 (프레임 기준 → 시간 환산).
