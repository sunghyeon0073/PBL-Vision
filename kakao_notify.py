"""
카카오톡 메시지 알림 모듈
- 감지 프로그램(safety_alarm.py 등)에서 import 해서 send_alert("메시지") 로 호출한다.
- 처음 한 번만 아래 순서로 토큰을 발급받는다.
    1) python kakao_notify.py setup      -> REST API 키·클라이언트 시크릿 입력 (kakao_config.json 생성)
    2) python kakao_notify.py url        -> 출력된 주소를 브라우저에서 열고 로그인/동의
    3) 이동된 주소의 code=... 값을 복사
    4) python kakao_notify.py auth <code> -> kakao_token.json 저장
    5) python kakao_notify.py test       -> 나에게 테스트 메시지 발송
"""
import json
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import requests

BASE = Path(__file__).resolve().parent
CONFIG_FILE = BASE / "kakao_config.json"
TOKEN_FILE = BASE / "kakao_token.json"

AUTH_URL = "https://kauth.kakao.com/oauth/authorize"
TOKEN_URL = "https://kauth.kakao.com/oauth/token"
MEMO_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"
FRIENDS_URL = "https://kapi.kakao.com/v1/api/talk/friends"
FRIEND_SEND_URL = "https://kapi.kakao.com/v1/api/talk/friends/message/default/send"
IMAGE_UPLOAD_URL = "https://kapi.kakao.com/v2/api/talk/message/image/upload"

COOLDOWN_SEC = 60          # 같은 종류의 알림은 이 시간 안에 다시 보내지 않음
_last_sent = {}
_alert_lock = threading.Lock()     # 쿨다운 검사~표시를 원자적으로 — 동시 중복 전송 방지
_token_lock = threading.Lock()

# 설정 파일 캐시: (mtime_ns, size)가 바뀌면 다시 읽는다 — pick/setup 수정이 즉시 반영됨
_config_cache = {"key": None, "cfg": None}
# 스레드별 requests.Session — keep-alive 연결 재사용 (알림 스레드/해시 스레드 각각)
_tls = threading.local()


def _session():
    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        _tls.session = s
    return s


# ---------- 설정 / 토큰 파일 ----------
DEFAULT_CONFIG = {
    "rest_api_key": "",
    "redirect_uri": "https://localhost",
    "client_secret": "",
    "link_url": "https://connect.raspberrypi.com",
    "friend_uuids": []
}


def setup_config():
    """REST API 키와 클라이언트 시크릿을 물어보고 kakao_config.json 을 만든다."""
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    print("카카오 디벨로퍼스 > 내 애플리케이션 > 앱 키 / 보안 메뉴의 값을 입력하세요. (엔터 = 기존 값 유지)")
    for key, label in [("rest_api_key", "REST API 키"), ("client_secret", "클라이언트 시크릿")]:
        val = input(f"{label} [{'설정됨' if cfg.get(key) else '없음'}]: ").strip()
        if val:
            cfg[key] = val
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    print("저장 완료:", CONFIG_FILE.name, "-> 다음: python kakao_notify.py url")


def load_config():
    """kakao_config.json을 읽는다. 파일이 바뀌지 않았으면 캐시를 반환한다."""
    if not CONFIG_FILE.exists():
        sys.exit("kakao_config.json 이 없습니다. 먼저 python kakao_notify.py setup 을 실행하세요.")
    st = CONFIG_FILE.stat()
    key = (st.st_mtime_ns, st.st_size)
    if _config_cache["key"] != key:
        cfg = dict(DEFAULT_CONFIG)
        cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        if not cfg["rest_api_key"]:
            sys.exit("REST API 키가 비어 있습니다. python kakao_notify.py setup 을 실행하세요.")
        _config_cache["key"] = key
        _config_cache["cfg"] = cfg
    return dict(_config_cache["cfg"])   # 사본 반환 — 호출자가 수정해도 캐시가 오염되지 않게


def save_token(data, old=None):
    token = dict(old or {})
    token["access_token"] = data["access_token"]
    token["expires_at"] = time.time() + data.get("expires_in", 0) - 60
    if "refresh_token" in data:            # 갱신 응답에는 없을 수도 있음
        token["refresh_token"] = data["refresh_token"]
    TOKEN_FILE.write_text(json.dumps(token, indent=2), encoding="utf-8")
    return token


def _secret(cfg, data):
    if cfg.get("client_secret"):
        data["client_secret"] = cfg["client_secret"]
    return data


# ---------- 토큰 발급 / 갱신 ----------
def auth_url(cfg, scope="talk_message"):
    q = urlencode({"response_type": "code", "client_id": cfg["rest_api_key"],
                   "redirect_uri": cfg["redirect_uri"], "scope": scope})
    return f"{AUTH_URL}?{q}"


def issue_token(cfg, code):
    r = _session().post(TOKEN_URL, data=_secret(cfg, {
        "grant_type": "authorization_code", "client_id": cfg["rest_api_key"],
        "redirect_uri": cfg["redirect_uri"], "code": code}), timeout=10)
    r.ok or print(r.text); r.raise_for_status()
    return save_token(r.json())


def get_access_token(cfg):
    # 경고 알림과 해시 전송 스레드가 동시에 토큰을 갱신하지 않도록 잠근다
    with _token_lock:
        return _load_or_refresh_token(cfg)


def _load_or_refresh_token(cfg):
    if not TOKEN_FILE.exists():
        raise RuntimeError("토큰이 없습니다. 'python kakao_notify.py url'부터 진행하세요.")
    token = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    if time.time() < token.get("expires_at", 0):
        return token["access_token"]
    r = _session().post(TOKEN_URL, data=_secret(cfg, {
        "grant_type": "refresh_token", "client_id": cfg["rest_api_key"],
        "refresh_token": token["refresh_token"]}), timeout=10)
    r.ok or print(r.text); r.raise_for_status()
    return save_token(r.json(), old=token)["access_token"]


# ---------- 메시지 발송 ----------
def upload_image(cfg, image_path):
    """사진 파일을 카카오 서버에 올리고 메시지에 넣을 이미지 URL을 받는다 (5MB 미만)"""
    with open(image_path, "rb") as fp:
        r = _session().post(IMAGE_UPLOAD_URL,
                          headers={"Authorization": f"KakaoAK {cfg['rest_api_key']}"},
                          files={"file": fp}, timeout=20)
    r.ok or print(r.text); r.raise_for_status()
    return r.json()["infos"]["original"]


def _template(cfg, text, image=None):
    link = {"web_url": cfg["link_url"], "mobile_web_url": cfg["link_url"]}
    if image:                       # 사진이 있으면 피드 템플릿
        lines = text.split("\n")
        return json.dumps({
            "object_type": "feed",
            "content": {
                "title": lines[0][:100],
                "description": "\n".join(lines[1:])[:200],
                "image_url": image["url"],
                "image_width": image.get("width", 640),
                "image_height": image.get("height", 480),
                "link": link,
            },
            "buttons": [{"title": "원격 화면 열기", "link": link}],
        }, ensure_ascii=False)
    return json.dumps({
        "object_type": "text",
        "text": text[:200],
        "link": link,
        "button_title": "원격 화면 열기",
    }, ensure_ascii=False)


def send_to_me(text, image=None):
    cfg = load_config()
    headers = {"Authorization": f"Bearer {get_access_token(cfg)}"}
    r = _session().post(MEMO_URL, headers=headers,
                      data={"template_object": _template(cfg, text, image)}, timeout=10)
    r.ok or print(r.text); r.raise_for_status()
    return r.json()


def send_to_friends(text, uuids=None, image=None):
    cfg = load_config()
    uuids = uuids or cfg.get("friend_uuids", [])
    if not uuids:
        return None
    headers = {"Authorization": f"Bearer {get_access_token(cfg)}"}
    r = _session().post(FRIEND_SEND_URL, headers=headers, data={
        "receiver_uuids": json.dumps(uuids[:5]),
        "template_object": _template(cfg, text, image)}, timeout=10)
    r.ok or print(r.text); r.raise_for_status()
    return r.json()


def list_friends():
    cfg = load_config()
    headers = {"Authorization": f"Bearer {get_access_token(cfg)}"}
    # friend_order 기본값(favorite)으로 부르면 즐겨찾기 안 한 친구가 빠질 수 있어 닉네임 순으로 전체 조회
    r = _session().get(FRIENDS_URL, headers=headers,
                     params={"friend_order": "nickname", "limit": 100}, timeout=10)
    r.ok or print(r.text); r.raise_for_status()
    return r.json()


def send_alert(text, kind="default", image_path=None):
    """감지 프로그램에서 부르는 함수. 같은 kind는 COOLDOWN_SEC 동안 한 번만 보낸다.
    image_path를 주면 사진을 올려서 사진이 들어간 메시지로 보낸다 (실패하면 글자만 보냄).
    실패해도 감지 프로그램이 멈추지 않도록 예외를 삼키고 False를 돌려준다.

    - 쿨다운 표시는 전송 '시도' 시점에 원자적으로 걸어 동시 중복 전송을 막고,
      실제로 한 채널이라도 배달되면 유지, 전부 실패하면 되돌려 다음 이벤트에서 재시도한다.
    - 나에게/친구에게는 서로 독립적으로 시도한다 (한쪽 실패가 다른 쪽을 건너뛰게 하지 않음).
    """
    now = time.time()
    with _alert_lock:
        if now - _last_sent.get(kind, 0) < COOLDOWN_SEC:
            return False
        _last_sent[kind] = now          # 전송 중 표시 — 동시 호출의 중복 전송 방지
    image = None
    if image_path:
        try:
            image = upload_image(load_config(), image_path)
        except Exception as e:
            print(f"[카카오 사진 업로드 실패, 글자만 보냄] {e}")
    delivered = False
    try:
        send_to_me(text, image)
        delivered = True
    except (Exception, SystemExit) as e:
        print(f"[카카오 알림 실패: 나] {e}")
    try:
        result = send_to_friends(text, image=image)
        if result is None:
            pass                        # 등록된 친구가 없으면 me 결과만이 기준
        elif result.get("successful_receiver_uuids") or not result.get("failure_info"):
            delivered = True
        else:
            print(f"[카카오 알림 친구 전송 실패] {result.get('failure_info')}")
    except (Exception, SystemExit) as e:
        print(f"[카카오 알림 실패: 친구] {e}")
    if not delivered:
        with _alert_lock:
            _last_sent[kind] = 0.0       # 전부 실패 — 쿨다운을 소비하지 않아 재시도 가능하게
        return False
    return True


def send_hash(seq, digest, label=""):
    """장부의 '블록번호:해시'를 나와 친구에게 보낸다 (위변조 확인용 외부 증거).
    빠지면 안 되므로 COOLDOWN_SEC 제한을 적용하지 않는다.
    한 명에게라도 보냈으면 True. 실패해도 예외를 내지 않는다."""
    # '번호:해시'는 복사하기 쉽게 한 줄에 따로 둔다 (글자 메시지는 200자까지)
    text = f"[장부 해시] {label[:60]}".rstrip() + f"\n{seq}:{digest}"
    sent = False
    # load_config는 설정이 없으면 sys.exit를 부르므로 SystemExit도 잡는다
    try:
        send_to_me(text)
        sent = True
    except (Exception, SystemExit) as e:
        print(f"[카카오 해시 전송 실패: 나] {seq}번 블록: {e}")
    # 나에게 보내기가 실패해도 친구에게는 보낸다
    try:
        result = send_to_friends(text)
        if result is not None:            # None이면 등록한 친구가 없음
            if result.get("successful_receiver_uuids"):
                sent = True
            if result.get("failure_info"):
                print(f"[카카오 해시 전송 일부 실패: 친구] {seq}번 블록")
    except (Exception, SystemExit) as e:
        print(f"[카카오 해시 전송 실패: 친구] {seq}번 블록: {e}")
    return sent


# ---------- 명령줄 ----------
if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "setup":
        setup_config()
        sys.exit()
    cfg = load_config()
    if cmd == "url":
        scope = "talk_message,friends" if "friends" in sys.argv else "talk_message"
        print("아래 주소를 브라우저에서 열고 로그인·동의하세요:\n")
        print(auth_url(cfg, scope))
    elif cmd == "auth" and len(sys.argv) > 2:
        issue_token(cfg, sys.argv[2])
        print("토큰 저장 완료:", TOKEN_FILE.name)
    elif cmd == "test":
        print(send_to_me("[테스트] 안전 감지 시스템 카카오톡 알림입니다."))
    elif cmd == "testimg" and len(sys.argv) > 2:
        img = upload_image(cfg, sys.argv[2])
        print("업로드:", img.get("url"))
        print(send_to_me("[테스트] 사진 알림\n사진이 함께 보이면 성공", img))
    elif cmd == "friends":
        print(json.dumps(list_friends(), ensure_ascii=False, indent=2))
    elif cmd == "pick":
        # 친구 목록을 번호로 보여 주고, 고른 친구의 uuid를 설정 파일에 저장
        elems = list_friends().get("elements", [])
        if not elems:
            sys.exit("받을 수 있는 친구가 없습니다. (친구가 앱에 로그인·동의했는지, 팀원으로 등록됐는지 확인)")
        for i, fr in enumerate(elems, 1):
            print(f"{i}. {fr.get('profile_nickname', '(이름 없음)')}")
        pick = input("알림 받을 친구 번호 (쉼표로 구분, 최대 5명): ")
        idx = [int(x) - 1 for x in pick.replace(" ", "").split(",") if x.isdigit()]
        cfg["friend_uuids"] = [elems[i]["uuid"] for i in idx if 0 <= i < len(elems)][:5]
        CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        print("저장 완료:", [elems[i].get("profile_nickname") for i in idx if 0 <= i < len(elems)][:5])
    elif cmd == "testfriend":
        print(send_to_friends("[테스트] 안전 감지 시스템 친구 알림입니다."))
    elif cmd == "hash":
        # 지금 장부의 최신 해시를 직접 보낸다 (전송에 실패했을 때 다시 보내기)
        import ledger
        if not ledger.DEFAULT_DB.is_file() or not (latest := ledger.head()):
            sys.exit("장부에 기록이 없습니다.")
        print("전송 성공" if send_hash(*latest, label="수동 전송") else "전송 실패")
    else:
        print("사용법: python kakao_notify.py setup | url [friends] | auth <code> | test | testimg <사진> | friends | pick | testfriend | hash")
