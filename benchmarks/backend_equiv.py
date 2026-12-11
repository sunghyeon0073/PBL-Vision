"""PyTorch vs OpenVINO 탐지 결과 동치성 검증 (정답 라벨 없는 이미지 — 동치성 검증용)

benchmarks/assets/ 의 실제 사진 + 변형 프레임에서 두 백엔드의 탐지 결과를 비교한다.
박스는 클래스+IoU로 매칭하며, 순서 차이는 무시한다.

    python -m benchmarks.backend_equiv
결과: benchmarks/results/backend_equiv_<ts>.json
"""
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import CONF_TABLE, FIRE_CLASSES, FIRE_CONF, IMGSZ
from detectors.ppe import check_violation

ASSETS = ROOT / "benchmarks" / "assets"


def _frames():
    frames = []
    for name in ("bus.jpg", "zidane.jpg"):
        p = ASSETS / name
        if p.exists():
            img = cv2.imread(str(p))
            img = cv2.resize(img, (640, 480))
            frames += [img, np.flipud(img), cv2.GaussianBlur(img, (5, 5), 0),
                       cv2.convertScaleAbs(img, alpha=0.7, beta=30)]
    # 합성 프레임 (검출이 거의 없는 경우 대비 저확신 포함)
    rng = np.random.default_rng(7)
    for i in range(4):
        f = rng.integers(0, 255, (480, 640, 3), dtype=np.uint8)
        cv2.rectangle(f, (40 + i * 30, 80), (220 + i * 30, 300), (200, 60, 60), -1)
        frames.append(f)
    return frames


def _iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return inter / max(1e-9, area_a + area_b - inter)


def _dets(result, names, min_confs):
    """predict 결과 → [(클래스id, conf, xyxy)] (백엔드 공통 후처리와 동일 기준)"""
    out = []
    if result.boxes is None or len(result.boxes) == 0:
        return out
    cls = result.boxes.cls.detach().cpu().numpy()
    conf = result.boxes.conf.detach().cpu().numpy()
    xyxy = result.boxes.xyxy.detach().cpu().numpy()
    for i in range(len(cls)):
        c = int(cls[i])
        nm = names[c] if isinstance(names, dict) else names[c]
        key = nm.lower() if isinstance(min_confs, dict) and nm.lower() in min_confs else nm
        thr = min_confs.get(key, min_confs.get(nm, 0.0)) if isinstance(min_confs, dict) else 0.0
        if float(conf[i]) >= thr:
            out.append((c, float(conf[i]), xyxy[i].tolist()))
    return out


def compare_model(stem, conf, names_key):
    from ultralytics import YOLO
    frames = _frames()
    models = {}
    for tag, path in (("torch", ROOT / f"{stem}.pt"),
                      ("openvino", ROOT / f"{stem}_openvino_model")):
        if not path.exists():
            print(f"[skip] {tag} 모델 없음: {path}")
            continue
        models[tag] = YOLO(str(path))
    if len(models) < 2:
        return None

    # conf 기준 테이블: ppe는 CONF_TABLE(이름 키), fire는 FIRE_CONF(이유 키→이름 매핑 필요)
    report = {"frames": len(frames), "per_frame": [], "totals": {}}
    total = {"count_diff": 0, "unmatched": 0, "max_dc": 0.0, "min_iou": 1.0, "n": 0}
    ppe_viol_diff = 0

    for fi, f in enumerate(frames):
        res = {}
        for tag, m in models.items():
            r = m.predict(f, imgsz=IMGSZ, conf=0.01, verbose=False)[0]
            res[tag] = _dets(r, m.names, conf)
        a, b = res.get("torch", []), res.get("openvino", [])
        # 클래스+IoU 매칭 (greedy)
        used = [False] * len(b)
        pairs, unmatched_a = [], []
        for ca, cfa, ba in a:
            best, bi = 0.0, -1
            for j, (cb, cfb, bb) in enumerate(b):
                if used[j] or cb != ca:
                    continue
                iou = _iou(ba, bb)
                if iou > best:
                    best, bi = iou, j
            if bi >= 0 and best >= 0.5:
                used[bi] = True
                pairs.append((ca, cfa, b[bi][1], ba, b[bi][2], best))
            else:
                unmatched_a.append((ca, cfa, ba))
        unmatched_b = [bb for j, bb in enumerate(b) if not used[j]]
        total["count_diff"] += abs(len(a) - len(b))
        total["unmatched"] += len(unmatched_a) + len(unmatched_b)
        for ca, cfa, cfb, ba, bb, iou in pairs:
            total["n"] += 1
            total["max_dc"] = max(total["max_dc"], abs(cfa - cfb))
            total["min_iou"] = min(total["min_iou"], iou)
        # PPE 위반 판정 동치성 (torch 결과 vs openvino 결과로 check_violation)
        if stem == "ppe_n":
            da = [(names_id_to_str(models["torch"].names, c), b_) for c, _, b_ in a]
            db = [(names_id_to_str(models["openvino"].names, c), b_) for c, _, b_ in b]
            va = check_violation(da)
            vb = check_violation(db)
            if va != vb:
                ppe_viol_diff += 1
        report["per_frame"].append({"i": fi, "torch": len(a), "ovino": len(b),
                                    "unmatched": len(unmatched_a) + len(unmatched_b)})

    total["ppe_violation_mismatch"] = ppe_viol_diff
    report["totals"] = total
    return report


def names_id_to_str(names, cid):
    return names[cid] if isinstance(names, dict) else names[cid]


def main():
    # PPE: CONF_TABLE는 클래스 '이름' 기준 → id→이름 변환 테이블을 만든다
    # fire: FIRE_CONF는 '이유' 기준이라 detect()에서 별도 처리 — 여기서는 클래스 id+conf만 비교
    out = {"ts": time.time(), "note": "conf=0.01 raw 비교 + PPE는 check_violation 동치성"}
    ppe = compare_model("ppe_n", CONF_TABLE, "names")
    if ppe:
        out["ppe_n"] = ppe
        print("ppe_n:", json.dumps(ppe["totals"]))
    fire = compare_model("fire_n", {k.lower(): v for k, v in FIRE_CONF.items()}, "names")
    if fire:
        out["fire_n"] = fire
        print("fire_n:", json.dumps(fire["totals"]))
    p = ROOT / "benchmarks" / "results" / f"backend_equiv_{int(time.time())}.json"
    p.write_text(json.dumps(out, indent=2))
    print("saved:", p)


if __name__ == "__main__":
    main()
