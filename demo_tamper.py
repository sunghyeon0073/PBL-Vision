"""
위조 시연: 가짜 감지 기록을 만들고, 여러 방법으로 조작한 뒤 검증한다.
임시 폴더에서만 작업하므로 실제 ledger.db 와 violations/ 는 건드리지 않는다.

실행:
    python demo_tamper.py           # 한 번에 실행
    python demo_tamper.py --step    # 발표용: 장면마다 Enter를 눌러 진행
"""
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import ledger

EVENTS = [
    (0, "ppe", "ALARM_ON", "안전모 미착용"),
    (1, "fire", "FLAME_ON", "라이터 불꽃 감지"),
    (0, "ppe", "ALARM_OFF", "정상 착용"),
    (1, "fire", "SMOKE_ON", "연기 감지"),
    (0, "ppe", "ALARM_ON", "안전조끼 미착용"),
]


def make_original(folder):
    """가짜 사진과 감지 기록으로 원본 장부를 만든다."""
    images = folder / ledger.IMAGE_DIR_NAME
    images.mkdir(parents=True)
    for i, (camera_id, category, event, detail) in enumerate(EVENTS, 1):
        photo = images / f"demo_cam{camera_id}_{i}.jpg"
        photo.write_bytes(os.urandom(256))      # 실제 사진 대신 임의의 데이터
        ledger.record_event(camera_id, category, event, detail, photo, db_path=folder / "ledger.db")


def run_sql(db, sql, params=()):
    with closing(sqlite3.connect(db)) as con, con:
        con.execute(sql, params)


def rehash_all(db):
    """공격자 흉내: 첫 블록부터 해시와 연결을 전부 다시 계산한다."""
    prev = ledger.GENESIS_HASH
    for block in ledger.read_blocks(db):
        block["prev_hash"] = prev
        prev = ledger.block_hash(block)
        run_sql(db, "UPDATE blocks SET prev_hash = ?, hash = ? WHERE seq = ?",
                (block["prev_hash"], prev, block["seq"]))


# ----- 조작 방법 -----
def nothing(folder):
    pass


def edit_record(folder):
    run_sql(folder / "ledger.db", "UPDATE blocks SET detail = '정상 착용' WHERE seq = 1")


def delete_middle(folder):
    run_sql(folder / "ledger.db", "DELETE FROM blocks WHERE seq = 3")


def swap_photo(folder):
    (folder / ledger.IMAGE_DIR_NAME / "demo_cam1_2.jpg").write_bytes(b"fake photo")


def edit_and_rehash(folder):
    edit_record(folder)
    rehash_all(folder / "ledger.db")


def delete_tail(folder):
    run_sql(folder / "ledger.db", "DELETE FROM blocks WHERE seq >= 4")


# (제목, 조작 함수, 장부 검사만으로 잡혀야 하는가, 외부 해시 비교로 잡혀야 하는가)
SCENES = [
    ("0. 조작 없음", nothing, False, False),
    ("1. 1번 기록의 '안전모 미착용'을 '정상 착용'으로 수정", edit_record, True, True),
    ("2. 중간의 3번 기록 삭제", delete_middle, True, True),
    ("3. 2번 기록의 사진 바꿔치기", swap_photo, True, True),
    ("4. 기록을 수정하고 체인 전체의 해시를 다시 계산", edit_and_rehash, False, True),
    ("5. 마지막 기록 2개(4, 5번) 삭제", delete_tail, False, True),
]


def report(label, problems):
    print(f"  [{label}] {'위조 발견' if problems else '통과'}")
    for line in problems[:3]:
        print(f"      - {line}")
    if len(problems) > 3:
        print(f"      - 외 {len(problems) - 3}건")


def main():
    step = "--step" in sys.argv[1:]
    all_as_expected = True
    with tempfile.TemporaryDirectory() as tmp:
        original = Path(tmp) / "original"
        make_original(original)
        anchor = ledger.head(original / "ledger.db")
        print("가짜 감지 기록 5건으로 장부를 만들었습니다.")
        print(f"외부에 보관할 값(카톡으로 보낼 값):\n  {anchor[0]}:{anchor[1]}")

        for n, (title, tamper, caught_inside, caught_anchor) in enumerate(SCENES):
            if step:
                input("\n[Enter] 다음 장면")
            folder = Path(tmp) / f"scene{n}"
            shutil.copytree(original, folder)     # 장면마다 원본에서 새로 시작
            tamper(folder)
            inside = ledger.verify(folder / "ledger.db")
            outside = ledger.verify(folder / "ledger.db", anchor=anchor)
            print(f"\n{title}")
            report("장부 검사만    ", inside)
            report("외부 해시 비교 ", outside)
            all_as_expected &= bool(inside) == caught_inside and bool(outside) == caught_anchor

    print("\n시연 결과가 예상과 같습니다." if all_as_expected
          else "\n오류: 예상과 다른 결과가 있습니다.")
    return 0 if all_as_expected else 1


if __name__ == "__main__":
    sys.exit(main())
