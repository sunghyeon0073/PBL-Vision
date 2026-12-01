# 팀 작업 규칙 (PBL-Vision)

3명이 같은 저장소에서 작업하면서 충돌을 줄이기 위한 규칙입니다.
처음 합류했거나 헷갈리면 이 문서부터 보세요.

## 1. 기본 원칙

1. **코드를 폴더에 복사해서 따로 만들지 않습니다.**
   - 모두 저장소 루트에 있는 같은 파일을 기준으로 작업합니다.
   - `내이름/프로젝트-main/` 같은 복사본 폴더는 만들지 않습니다.
2. **각자 자기 브랜치에서 작업합니다.** `main`이나 `dev`에 바로 push하지 않습니다.
3. **dev를 자주 가져옵니다.** 작업을 시작할 때, 그리고 PR을 올리기 전에 가져옵니다.
4. **PR은 작게 올립니다.** 기능 하나, 수정 하나 단위로, 하루 이상 쌓아 두지 않습니다.
5. **자기 담당 파일 위주로 고칩니다.** 남의 담당 파일을 고쳐야 하면 먼저 단톡에 말합니다.

## 2. 브랜치 구조

```
main      발표·제출용 안정 버전 (dev에서만 PR로 합침)
 └─ dev   통합 브랜치 (모든 작업은 여기로 PR)
     ├─ feature/<이름>-<기능>   예) feature/sh-kakao-friends, feature/su-fire-tuning
     ├─ fix/<이름>-<내용>       예) fix/su-fire-box-flicker
     └─ docs/<내용>             예) docs/report-1201
```

- 브랜치는 **항상 최신 dev에서** 만듭니다.
- 합친(merge) 브랜치는 지웁니다. 깃허브 PR 화면의 **Delete branch** 버튼을 쓰면 됩니다.
- 예전 개인 브랜치(`sh`, `Su`, `docs`)는 지금 작업이 dev에 다 들어간 것을 확인한 뒤 정리합니다.

## 3. 담당 파일

| 파일 | 내용 | 담당 |
|---|---|---|
| `detectors/ppe.py` | 안전모·조끼 위반 판단 | (이름) |
| `detectors/fire.py` | 화재·연기 감지 | (이름) |
| `detectors/light.py` | 조도 감지 | (이름) |
| `detectors/env.py` | 2번 카메라 화면 (fire + light 묶음) | (이름) |
| `events.py`, `kakao_notify.py` | 기록·카카오 알림 | 성현 |
| `hud.py` | 화면 디자인 | (이름) |
| `config.py` | 설정값 | 각자 **자기 구역만** (`# --- ... ---`) |
| `safety_alarm.py`, `alarm.py`, `camera_worker.py`, `hardware.py` | 공통 뼈대 | 고치기 전에 단톡 공유 |

> (이름) 칸은 팀에서 정해서 채워 주세요.

## 4. 매일 작업 순서

```bash
# 1) 최신 dev 받기
git switch dev
git pull

# 2) 내 브랜치 만들기 (이미 있으면 git switch feature/...)
git switch -c feature/sh-kakao-friends

# 3) 작업 → 자주 커밋
git add events.py
git commit -m "feat: 친구에게 보내기 추가"

# 4) PR 올리기 전에 dev 최신 내용 합치기 (충돌이 나면 여기서 내 컴퓨터에서 해결)
git fetch origin
git merge origin/dev

# 5) 올리기
git push -u origin feature/sh-kakao-friends
```

6. 깃허브에서 **Compare & pull request**를 누르고 **base: `dev`**로 PR을 만듭니다. base가 main이 아닌지 꼭 확인하세요.
7. 팀원 1명이 확인한 뒤 **Merge**합니다.
8. 다시 1)부터 반복합니다.

## 5. 커밋 메시지

| 머리말 | 언제 |
|---|---|
| `feat:` | 기능 추가 |
| `fix:` | 버그 수정 |
| `refactor:` | 동작은 그대로, 구조만 정리 |
| `docs:` | 문서, 보고서 |
| `chore:` | 설정, 모델 파일, .gitignore 등 |

## 6. 절대 올리지 않는 것

- `kakao_config.json`, `kakao_token.json`, 키·비밀번호가 들어간 파일 (`.gitignore`에 들어 있음)
- `venv/`, `violations/`
- `git add .`을 쓰기 전에는 반드시 `git status`로 무엇이 올라가는지 확인합니다.

## 7. 충돌이 났을 때

1. 당황하지 말고 `git status`로 어떤 파일이 충돌했는지 봅니다.
2. 파일을 열어 `<<<<<<<`, `=======`, `>>>>>>>` 사이에서 남길 코드를 고르고, 표시 줄을 지웁니다.
3. 남의 담당 코드라면 혼자 정하지 말고 담당자와 같이 봅니다.
4. 다 고친 다음 진행합니다.
   ```bash
   git add <파일>
   git commit
   ```

## 8. 진행 중인 정리 작업

### 8-1. `safety_alarm.py` 기능별 분리 (refactor/split-modules)
- 이 PR이 dev에 합쳐질 때까지 **`safety_alarm.py`는 고치지 말아 주세요.** 고칠 게 있으면 메모해 두었다가, 합쳐진 뒤 해당 파일에서 고칩니다.
- 동작은 바꾸지 않고 파일만 나눴습니다. 실행 명령(`python safety_alarm.py`)도 그대로입니다.

### 8-2. `Su/SafeWatch-main` 정리 (다음 PR)
루트 코드에 이미 통합된 내용이 많습니다. 필요한 파일만 확인해서 옮기고, 폴더는 지울 예정입니다.

| 파일 | 처리 (안) |
|---|---|
| `fire_n.pt`, `fire_n_ncnn_model/` | 루트로 이동 (지금은 `find_model`이 이 폴더도 찾아서 동작 중) |
| `training/train_fire.py`, `train_fire_colab.ipynb` | 루트 `training/`으로 이동 |
| `runs/detect/fire_n/results.csv` | `training/results_fire_n.csv`로 이동 |
| `HANDOFF.md` | `docs/`로 이동 (경로·명령을 루트 기준으로 수정) |
| `safety_alarm.py` | 삭제. 카메라 1대 버전이고, 루트 버전에 모두 통합됨 |
| `requirements.txt`, `requirements-mac.txt` | 루트 `requirements.txt`와 비교해서 필요한 줄만 합치고 삭제 |

옮긴 다음에는 `hardware.py`의 `find_model`에서 `Su/SafeWatch-main` 경로를 뺍니다.
**작성자(Su) 확인을 받은 뒤 진행합니다.**
