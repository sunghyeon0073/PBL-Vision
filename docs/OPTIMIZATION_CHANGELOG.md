# 최적화 변경 이력 (CHANGELOG)

원본 백업: `orig_backup/` — 각 항목은 독립적이라 필요 시 부분 원복 가능.

## C1. HUD 텍스트 스프라이트 캐시 — `hud.py`

- 추가: `_SPRITE_CACHE_MAX`(512), `_sprite_cache`(OrderedDict LRU), `_sprite_lock`, `_fonts_lock`, `_probe_img/_probe_draw`, `_text_len_cache`, `_get_sprite()`, `_render_sprite()`, `_blit_text()`, `_text_width()`
- 변경: `_font()` 잠금 추가, `_Text.render()` 한글 경로를 전체 프레임 PIL 변환 → 스프라이트 알파 합성으로 교체, `_draw_boxes`/`_top_bar`/`switch_hint`의 `getlength` 호출을 `_text_width` 캐시로 교체
- 변경: `switch_hint()`의 `img.copy()` 제거 (호출자가 새 버퍼 전달)
- 이유: 매 프레임 BGR↔RGB 전체 변환 2회 + PIL 전체 이미지 생성 제거
- 위험: 낮음 — 픽셀 비교 테스트로 시각 동일성 검증 (최대 채널 차 ≤4)
- 원복: `orig_backup/hud.py`로 파일 교체

## C2. 이벤트 비동기 레코더 — `events.py`

- 추가: `_RECORDER_Q`(maxsize=512), `_recorder_io`, `_recorder_thread`, `_notify_pool`(단일 워커), `start_recorder()`, `_recorder_loop()`, `_process_event()`, `shutdown()`
- 변경: `handle_event()` → 큐 투입만 수행, 이벤트 시점 `time.time()`/`reasons` 스냅샷을 아이템에 포함
- 변경: `save_snapshot()`에 `reasons`, `when` 선택 인자 추가 (기본값=기존 동작)
- 변경: `notify()` → 스레드 생성 대신 단일 풀에 submit
- 이유: 메인 루프의 JPEG/디스크 I/O 블로킹 제거, 스레드 남발 제거
- 불변 조건: FIFO 순서 보존, ON/OFF/SNAP 유실 없음, 종료 시 drain, CSV 형식 동일, 장부 제출 순서 = 이벤트 순서
- 위험: 중간 — 순서/종료 처리를 테스트로 검증
- 원복: `orig_backup/events.py` + `safety_alarm.py`의 `start_recorder`/drain 부분 제거

## C3. 화면 합성 캐시 — `safety_alarm.py`, `camera_worker.py`

- `camera_worker.py`: `views_rev` 카운터 추가, `set_views()`가 동일 객체면 버전 미증가, `_ns_cache`로 no_signal 캐시, `_apply_ops()`에서 감지기 구성 변경 시 캐시 무효화
- `safety_alarm.py`: `no_cam_view` 상수화, `screen_cache`로 `(worker.id, views_rev, 전환상태)` 키 합성 재사용, `finally`에서 `events_q` 잔여 drain → `events_mod.shutdown()` → `f.close()` → `ledger_hook.close()` 순서 정리
- 이유: 화면 무변화 시간에 hconcat/힌트 렌더링/NO SIGNAL 재생성 생략
- 위험: 낮음~중간 — 버전 키 설계로 stale 화면 방지
- 원복: 두 파일을 `orig_backup/`에서 복원

## C4. 카카오 알림 — `kakao_notify.py`

- `load_config()`: (mtime_ns, size) 기반 캐시, 반환 시 사본
- `_session()`: threading.local `requests.Session` 재사용, 모든 API 호출을 `_session().post/get`으로 교체
- `send_alert()`: `_alert_lock`으로 쿨다운 원자화, 실패 시 쿨다운 복원(재시도 허용), 부분 성공 배달 인정, me/friends 독립 try
- 이유: 알림 유실 방지, 중복 전송 방지, 연결 재사용
- 위험: 낮음 — Mock 테스트 8건
- 원복: `orig_backup/kakao_notify.py`

## C5. 후처리/조도 — `detectors/ppe.py`, `detectors/fire.py`, `detectors/light.py`

- `ppe.py`: `check_violation` 단일 순회 분류, `__call__`에서 cls/conf/xyxy numpy 일괄 변환, `_names` 캐시
- `fire.py`: `detect` 동일 일괄 변환, `_names` 캐시
- `light.py`: `np.mean` → `cv2.mean` (동치성 사전 검증)
- 이유: 박스별 텐서 슬라이스 오버헤드·Python 반복 제거
- 위험: 낮음 — 결과 형식/판정 동일, 테스트 통과
- 원복: `orig_backup/detectors/`

## C6. 의존성 — `requirements.txt`

- `pillow`, `numpy` 명시 추가 (직접 import하지만 전이 의존에만 의존하던 상태)
