"""
안전 감지 화면(HUD) 그리기
- 감지 박스: 모서리 브래킷 + 반투명 박스 + 라벨 칩
- 상단 바: 시스템 이름, 카메라, REC, 시계, FPS
- 하단 바: 상태(SAFE/WARNING), 안전모·조끼 체크, 사람 수, 경고 횟수
- 경고 중: 빨간 테두리가 깜빡임, 경고 직전에는 판정 진행 바 표시
- draw(): 1번 카메라(안전장비), draw_env(): 2번 카메라(화재·연기·조도)
한글은 PIL로 그린다 (맑은 고딕 / 나눔고딕). 폰트가 없으면 영어로 표시.
"""
import math
import threading
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ----- 색상 (BGR) -----
CYAN = (255, 200, 0)
GREEN = (90, 220, 90)
RED = (60, 60, 255)
AMBER = (0, 190, 255)
WHITE = (240, 240, 240)
GRAY = (150, 150, 150)
DARK = (25, 22, 20)
ORANGE = (0, 110, 255)
SMOKE = (190, 190, 190)

# 클래스별 색상과 라벨 (한글, 영어)
STYLE = {
    "Person": (CYAN, "작업자", "PERSON"),
    "Hardhat": (GREEN, "안전모", "HELMET"),
    "Safety Vest": (GREEN, "안전조끼", "VEST"),
    "NO-Hardhat": (RED, "안전모 없음", "NO HELMET"),
    "NO-Safety Vest": (RED, "조끼 없음", "NO VEST"),
    "fire": (ORANGE, "화재", "FIRE"),
    "flame": (ORANGE, "화재", "FIRE"),
    "smoke": (SMOKE, "연기", "SMOKE"),
}
REASON_EN = {"안전모 미착용": "NO HELMET", "안전조끼 미착용": "NO VEST",
             "화재 감지": "FIRE", "연기 감지": "SMOKE", "조도 부족": "LOW LIGHT"}

FONT_CANDIDATES = {
    False: ["C:/Windows/Fonts/malgun.ttf",
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"],
    True: ["C:/Windows/Fonts/malgunbd.ttf",
           "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
           "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"],
}
_font_path = {b: next((p for p in c if Path(p).exists()), None) for b, c in FONT_CANDIDATES.items()}
_font_path[True] = _font_path[True] or _font_path[False]
KOREAN = _font_path[False] is not None
_fonts = {}
_fonts_lock = threading.Lock()


def _font(size, bold=False):
    key = (size, bold)
    font = _fonts.get(key)
    if font is None:
        with _fonts_lock:
            font = _fonts.get(key)
            if font is None:
                font = ImageFont.truetype(_font_path[bold], size)
                _fonts[key] = font
    return font


# ----- 텍스트 스프라이트 캐시 -----
# 한글 텍스트를 매 프레임 전체 프레임 PIL 변환으로 그리지 않고, 문자열별로 한 번만
# 투명 타일(RGBA)로 렌더링해 캐시한 뒤 필요한 위치에만 알파 합성한다.
# 캐시는 LRU로 제한해 FPS/시계처럼 계속 바뀌는 문자열이 무한히 쌓이지 않게 한다.
_SPRITE_CACHE_MAX = 512
_sprite_cache = OrderedDict()      # (text,size,color,bold,anchor) -> (rgba_array, x_off, y_off)
_sprite_lock = threading.Lock()
_probe_img = Image.new("RGB", (1, 1))
_probe_draw = ImageDraw.Draw(_probe_img)
_text_len_cache = {}               # (text,size,bold) -> getlength 결과 (작은 문자열 집합이라 상한 불필요)


def _get_sprite(text, size, color, bold, anchor):
    """텍스트를 RGBA 스프라이트로 렌더링 (캐시). 반환: (배열, x오프셋, y오프셋)

    오프셋은 '앵커 지점' 기준 스프라이트 좌상단 위치. 스프라이트 (0,0)은
    이미지 좌표 (anchor_xy + offset) 에 해당한다.
    """
    key = (text, size, color, bold, anchor)
    with _sprite_lock:
        hit = _sprite_cache.get(key)
        if hit is not None:
            _sprite_cache.move_to_end(key)
            return hit
        if len(_sprite_cache) >= _SPRITE_CACHE_MAX:
            _sprite_cache.popitem(last=False)
        sprite = _render_sprite(text, size, color, bold, anchor)
        _sprite_cache[key] = sprite
        return sprite


def _render_sprite(text, size, color, bold, anchor):
    font = _font(size, bold)
    # 앵커를 (0,0)에 놓았을 때 잉크가 차지하는 영역
    x0, y0, x1, y1 = _probe_draw.textbbox((0, 0), text, font=font, anchor=anchor)
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    tile = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    # 타일 위에서 같은 앵커를 (-x0,-y0)에 두면 잉크 좌상단이 (0,0)이 된다
    ImageDraw.Draw(tile).text((-x0, -y0), text, font=font, anchor=anchor,
                              fill=(*color[::-1], 255))
    return np.asarray(tile), x0, y0


def _blit_text(img, sprite, ax, ay):
    """스프라이트를 img의 (ax,ay) 앵커 위치에 알파 합성 (BGR 이미지)"""
    rgba, ox, oy = sprite
    px, py = int(ax + ox), int(ay + oy)
    rh, rw = rgba.shape[:2]
    H, W = img.shape[:2]
    # 경계 클리핑
    sx = max(0, -px)
    sy = max(0, -py)
    dx = max(0, px)
    dy = max(0, py)
    cw = min(rw - sx, W - dx)
    ch = min(rh - sy, H - dy)
    if cw <= 0 or ch <= 0:
        return
    src = rgba[sy:sy + ch, sx:sx + cw]
    dst = img[dy:dy + ch, dx:dx + cw]
    a = src[:, :, 3:4].astype(np.float32) * (1.0 / 255.0)
    # PIL 원본은 RGB 공간에서 합성 후 BGR로 변환 — 채널별 선형 혼합이라
    # BGR에서 직접 합성해도 결과가 동일하다 (채널 독립)
    rgb = src[:, :, :3]
    blended = (rgb[:, :, ::-1].astype(np.float32) * a
               + dst.astype(np.float32) * (1.0 - a))
    dst[:] = blended.astype(np.uint8)


class _Text:
    """글자는 모아 두었다가 마지막에 한 번에 그린다 (속도)"""

    def __init__(self):
        self.items = []

    def add(self, text, xy, size=16, color=WHITE, bold=False, anchor="la"):
        self.items.append((text, xy, size, color, bold, anchor))

    def render(self, img):
        if not self.items:
            return img
        if not KOREAN:   # 폰트가 없으면 OpenCV 기본 글꼴 (영어만)
            for text, (x, y), size, color, _, anchor in self.items:
                scale = size / 30
                (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
                x -= w if anchor[0] == "r" else w // 2 if anchor[0] == "m" else 0
                y += h // 2 if anchor[1] == "m" else h if anchor[1] == "a" else 0
                cv2.putText(img, text, (int(x), int(y)), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)
            return img
        # 한글: 캐시된 텍스트 스프라이트를 해당 위치에만 알파 합성.
        # 전체 프레임 BGR→RGB→PIL→RGB→BGR 변환(프레임당 2회 대용량 복사)을 없앤다.
        for text, xy, size, color, bold, anchor in self.items:
            _blit_text(img, _get_sprite(text, size, color, bold, anchor), *xy)
        return img


def _label(ko, en):
    return ko if KOREAN else en


def _text_width(text, size, bold):
    """PIL 글자 폭 — 같은 문자열은 매 프레임 반복 측정하지 않는다"""
    key = (text, size, bold)
    w = _text_len_cache.get(key)
    if w is None:
        w = _font(size, bold).getlength(text)
        _text_len_cache[key] = w
    return w


def _panel(img, x1, y1, x2, y2, color=DARK, alpha=0.6):
    x1, y1 = max(0, x1), max(0, y1)
    roi = img[y1:y2, x1:x2]
    if roi.size:
        img[y1:y2, x1:x2] = cv2.addWeighted(roi, 1 - alpha, np.full_like(roi, color), alpha, 0)


def _brackets(img, x1, y1, x2, y2, color, t=3):
    L = int(max(12, min(x2 - x1, y2 - y1) * 0.2))
    for (cx, cy, dx, dy) in [(x1, y1, 1, 1), (x2, y1, -1, 1), (x1, y2, 1, -1), (x2, y2, -1, -1)]:
        cv2.line(img, (cx, cy), (cx + dx * L, cy), color, t, cv2.LINE_AA)
        cv2.line(img, (cx, cy), (cx, cy + dy * L), color, t, cv2.LINE_AA)


def _pill(img, txt, x, y, w, h, color, label, size=15, bold=True, alpha=0.85):
    _panel(img, x, y, x + w, y + h, color, alpha)
    txt.add(label, (x + w // 2, y + h // 2), size, WHITE, bold, "mm")


def _draw_boxes(img, txt, dets):
    """감지 박스: 모서리 브래킷 + 반투명 박스 + 라벨 칩"""
    placed = []   # 이미 그린 라벨 위치 (겹치면 아래로 밀기)
    for name, conf, (x1, y1, x2, y2) in sorted(dets, key=lambda d: d[0] != "Person"):
        x1, y1, x2, y2 = map(int, (x1, y1, x2, y2))
        color, ko, en = STYLE.get(name, (WHITE, name, name))
        _panel(img, x1, y1, x2, y2, color, 0.08 if name == "Person" else 0.15)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 1, cv2.LINE_AA)
        _brackets(img, x1, y1, x2, y2, color)
        label = f"{_label(ko, en)} {conf * 100:.0f}%"
        tw = _text_width(label, 13, True) if KOREAN else len(label) * 8
        lw = int(tw + 14)
        if name == "Person":          # 사람 라벨은 박스 오른쪽 위, 장비 라벨은 박스 안쪽 왼쪽 위 (겹침 방지)
            ly = y1 - 22 if y1 > 70 else y1 + 2
            x1 = max(0, x2 - lw)
        else:
            ly = y1 + 3
            x1 += 3
        while any(x1 < px2 and x1 + lw > px1 and ly < py2 and ly + 20 > py1 for px1, py1, px2, py2 in placed):
            ly += 22
        placed.append((x1, ly, x1 + lw, ly + 20))
        _panel(img, x1, ly, x1 + lw, ly + 20, color, 0.85)
        txt.add(label, (x1 + 7, ly + 10), 13, DARK if color not in (RED, ORANGE) else WHITE, True, "lm")


def _alarm_border(img, now):
    """경고 중: 빨간 테두리 깜빡임"""
    H, W = img.shape[:2]
    pulse = 0.5 + 0.5 * math.sin(now * 8)
    _panel(img, 0, 0, W, H, RED, 0.10 * pulse)
    cv2.rectangle(img, (0, 0), (W - 1, H - 1), RED, int(4 + 6 * pulse))


def _top_bar(img, txt, title, state, now):
    """상단 바: 시스템 이름, 카메라, REC, 시계, FPS"""
    W = img.shape[1]
    _panel(img, 0, 0, W, 44, DARK, 0.75)
    cv2.line(img, (0, 44), (W, 44), CYAN, 1)
    cv2.circle(img, (20, 22), 6, CYAN, -1, cv2.LINE_AA)
    txt.add(title, (34, 22), 17, WHITE, True, "lm")
    tw = _text_width(title, 17, True) if KOREAN else len(title) * 10
    txt.add(f"CAM {state['camera']:02d}", (int(34 + tw + 16), 22), 13, GRAY, False, "lm")
    if int(now * 2) % 2 == 0:
        cv2.circle(img, (W - 250, 22), 5, RED, -1, cv2.LINE_AA)
    txt.add("REC", (W - 240, 22), 13, RED, True, "lm")
    txt.add(datetime.now().strftime("%Y-%m-%d  %H:%M:%S"), (W - 200, 22), 14, WHITE, False, "lm")
    txt.add(f"{state['fps']:.0f} FPS · {state['ms']:.0f}ms", (W - 12, 58), 12, GRAY, False, "ra")


def _progress(img, txt, progress, label):
    """경고 직전: 판정 진행 바 (하단 바 바로 위)"""
    H, W = img.shape[:2]
    bw = 220
    bx, by = (W - bw) // 2, H - 64 - 36
    _panel(img, bx, by, bx + bw, by + 26, DARK, 0.7)
    cv2.rectangle(img, (bx + 6, by + 18), (bx + 6 + int((bw - 12) * progress), by + 22), AMBER, -1)
    txt.add(label, (bx + bw // 2, by + 9), 12, AMBER, True, "mm")


def draw(frame, dets, state):
    """
    frame : 원본 BGR 영상
    dets  : [(클래스이름, 확신도, [x1,y1,x2,y2]), ...]
    state : dict(alarm, reasons, progress(0~1), fps, ms, camera, events, alarm_sec,
                 helmet, vest, persons)  helmet/vest = True / False / None(판단 불가)
    """
    img = frame.copy()
    H, W = img.shape[:2]
    txt = _Text()
    now = time.time()

    _draw_boxes(img, txt, dets)
    if state["alarm"]:
        _alarm_border(img, now)
    _top_bar(img, txt, state.get("title", "AI SAFETY MONITOR"), state, now)

    # ----- 경고 직전: 판정 진행 바 -----
    if not state["alarm"] and state["progress"] > 0:
        _progress(img, txt, state["progress"], _label("미착용 판정 중...", "CHECKING..."))

    # ----- 하단 바 -----
    BH = 64
    top = H - BH
    _panel(img, 0, top, W, H, DARK, 0.78)
    cv2.line(img, (0, top), (W, top), RED if state["alarm"] else CYAN, 2 if state["alarm"] else 1)

    # 상태 표시
    if state["alarm"]:
        _pill(img, txt, 12, top + 12, 130, 40, RED, "WARNING", 17)
        reasons = state["reasons"]
        if KOREAN:
            parts = [k for k, w in (("안전모", "안전모"), ("조끼", "조끼")) if any(w in r for r in reasons)]
            msg = "·".join(parts) + " 미착용"
        else:
            msg = " / ".join(REASON_EN.get(r, r) for r in reasons)
        txt.add(msg, (154, top + 22), 16, (120, 120, 255), True, "lm")
        txt.add(f"{_label('경고 지속', 'DURATION')} {state['alarm_sec']:.0f}s", (154, top + 44), 12, GRAY, False, "lm")
    elif state["persons"] == 0 and state["helmet"] is None:
        _pill(img, txt, 12, top + 12, 130, 40, (90, 90, 90), "STANDBY", 17)
        txt.add(_label("작업자 대기 중", "WAITING FOR WORKER"), (154, top + 32), 15, GRAY, False, "lm")
    elif state["progress"] > 0:
        _pill(img, txt, 12, top + 12, 130, 40, (0, 140, 200), "CHECK", 17)
        txt.add(_label("보호구 확인 중", "CHECKING PPE"), (154, top + 32), 15, AMBER, True, "lm")
    else:
        _pill(img, txt, 12, top + 12, 130, 40, (60, 160, 60), "SAFE", 17)
        txt.add(_label("보호구 정상 착용", "PPE OK"), (154, top + 32), 15, GREEN, True, "lm")

    # 보호구 체크 (안전모 / 조끼)
    cx = W - 330
    for i, (ko, en, ok) in enumerate([("안전모", "HELMET", state["helmet"]), ("조끼", "VEST", state["vest"])]):
        x = cx + i * 95
        color = GRAY if ok is None else GREEN if ok else RED
        cv2.circle(img, (x + 12, top + 32), 10, color, -1 if ok is not None else 2, cv2.LINE_AA)
        if ok is True:
            cv2.polylines(img, [np.array([(x + 7, top + 32), (x + 11, top + 36), (x + 18, top + 27)])], False, DARK, 2, cv2.LINE_AA)
        elif ok is False:
            cv2.line(img, (x + 8, top + 28), (x + 16, top + 36), WHITE, 2, cv2.LINE_AA)
            cv2.line(img, (x + 16, top + 28), (x + 8, top + 36), WHITE, 2, cv2.LINE_AA)
        txt.add(_label(ko, en), (x + 28, top + 32), 14, WHITE, True, "lm")

    # 통계
    sx = W - 130
    txt.add(f"{_label('작업자', 'PERSON')}  {state['persons']}", (sx, top + 22), 13, WHITE, False, "lm")
    txt.add(f"{_label('경고', 'EVENTS')}  {state['events']}", (sx, top + 44), 13, RED if state["events"] else WHITE, False, "lm")
    cv2.line(img, (sx - 14, top + 12), (sx - 14, top + BH - 12), (70, 70, 70), 1)

    return txt.render(img)


def switch_hint(img, ko, en):
    """전환 모드: 상단 바 아래 왼쪽에 '클릭하면 전환' 안내 버튼.
    img를 직접 수정해 반환한다 — 호출자는 매번 새로 합성한 화면 버퍼를 넘겨야 한다."""
    txt = _Text()
    label = _label(ko, en)
    tw = _text_width(label, 13, True) if KOREAN else len(label) * 8
    _pill(img, txt, 10, 52, int(tw + 24), 26, CYAN, label, 13, True, 0.55)
    return txt.render(img)


def no_signal(camera, title, size=(640, 480)):
    """카메라 영상이 없을 때 보여 줄 화면"""
    W, H = size
    img = np.full((H, W, 3), DARK, np.uint8)
    txt = _Text()
    txt.add(title, (W // 2, H // 2 - 20), 18, WHITE, True, "mm")
    txt.add(f"CAM {camera:02d}  NO SIGNAL", (W // 2, H // 2 + 14), 16, RED, True, "mm")
    return txt.render(img)


def draw_env(frame, dets, state):
    """
    2번 카메라(공장 안전) 화면
    dets  : [(클래스이름, 확신도, [x1,y1,x2,y2]), ...]  (fire / smoke)
    state : dict(alarm, reasons, progress(0~1), fps, ms, camera, events, alarm_sec,
                 brightness(0~255), dark_level, fire_enabled, checking('fire'/'light'))
    """
    img = frame.copy()
    H, W = img.shape[:2]
    txt = _Text()
    now = time.time()

    _draw_boxes(img, txt, dets)
    if state["alarm"]:
        _alarm_border(img, now)
    _top_bar(img, txt, "FIRE · LIGHT MONITOR", state, now)
    light_check = state.get("checking") == "light"
    if not state["alarm"] and state["progress"] > 0:
        _progress(img, txt, state["progress"],
                  _label("조도 판정 중..." if light_check else "화재 판정 중...", "CHECKING..."))

    # ----- 하단 바 -----
    BH = 64
    top = H - BH
    _panel(img, 0, top, W, H, DARK, 0.78)
    cv2.line(img, (0, top), (W, top), RED if state["alarm"] else CYAN, 2 if state["alarm"] else 1)

    reasons = state["reasons"]
    if state["alarm"]:
        fire = any(r in ("화재 감지", "연기 감지") for r in reasons)
        pill = "FIRE" if "화재 감지" in reasons else "SMOKE" if fire else "DARK"
        _pill(img, txt, 12, top + 12, 130, 40, RED if fire else (0, 140, 200), pill, 17)
        msg = " · ".join(reasons) if KOREAN else " / ".join(REASON_EN.get(r, r) for r in reasons)
        txt.add(msg, (154, top + 22), 16, (120, 120, 255) if fire else AMBER, True, "lm")
        txt.add(f"{_label('경고 지속', 'DURATION')} {state['alarm_sec']:.0f}s", (154, top + 44), 12, GRAY, False, "lm")
    elif state["progress"] > 0:
        _pill(img, txt, 12, top + 12, 130, 40, (0, 140, 200), "CHECK", 17)
        msg = _label("조도 낮음 확인 중", "CHECKING LIGHT") if light_check else _label("화재 확인 중", "CHECKING FIRE")
        txt.add(msg, (154, top + 32), 15, AMBER, True, "lm")
    else:
        _pill(img, txt, 12, top + 12, 130, 40, (60, 160, 60), "SAFE", 17)
        if state["fire_enabled"]:
            msg = _label("화재·조도 정상", "FIRE / LIGHT OK")
        else:
            msg = _label("조도 정상 (화재 모델 없음)", "LIGHT OK (NO FIRE MODEL)")
        txt.add(msg, (154, top + 32), 15, GREEN, True, "lm")

    # 조도 게이지 (밝기 0~255, 흰 선 = 기준값)
    gx, gw = W - 330, 170
    b, lv = state["brightness"], state["dark_level"]
    ok = b >= lv
    txt.add(f"{_label('조도', 'LIGHT')}  {b:.0f}", (gx, top + 20), 13, WHITE if ok else AMBER, True, "lm")
    cv2.rectangle(img, (gx, top + 34), (gx + gw, top + 44), (70, 70, 70), -1)
    cv2.rectangle(img, (gx, top + 34), (gx + int(gw * min(b, 255) / 255), top + 44), GREEN if ok else AMBER, -1)
    tx = gx + int(gw * lv / 255)
    cv2.line(img, (tx, top + 30), (tx, top + 48), WHITE, 2)

    # 통계
    sx = W - 130
    on = state["fire_enabled"]
    txt.add(f"{_label('화재', 'FIRE')}  {'ON' if on else 'OFF'}", (sx, top + 22), 13, WHITE if on else GRAY, False, "lm")
    txt.add(f"{_label('경고', 'EVENTS')}  {state['events']}", (sx, top + 44), 13, RED if state["events"] else WHITE, False, "lm")
    cv2.line(img, (sx - 14, top + 12), (sx - 14, top + BH - 12), (70, 70, 70), 1)

    return txt.render(img)
