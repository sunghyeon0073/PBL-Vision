"""
감지 기록 위변조 탐지 장부 (SQLite + SHA-256 해시 체인)

감지 코드에서 사용:
    import ledger
    seq, head_hash = ledger.record_event(0, "ppe", "ALARM_ON", "안전모 미착용", img_path)

명령줄:
    python ledger.py verify                     # 장부와 사진 검증
    python ledger.py verify --anchor 10:<해시>  # 외부(카톡)에 남긴 해시와도 비교
    python ledger.py head                       # 최신 블록 번호와 해시
    python ledger.py backup copy.db             # 실행 중에도 안전하게 장부 사본 만들기

주의: 장부 안의 검사만으로는 '체인 전체 재계산'과 '마지막 기록 삭제'를 잡을 수 없다.
      head 값을 외부에 보관하고 --anchor 로 비교해야 한다.
      마지막으로 보관한 해시 이후의 기록은 아직 보호되지 않는다.
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DEFAULT_DB = BASE / "ledger.db"
IMAGE_DIR_NAME = "violations"      # 사진 폴더 (장부 파일과 같은 위치)
GENESIS_HASH = "0" * 64            # 첫 번째 블록의 이전 해시
LOCK_TIMEOUT_SEC = 10              # 다른 프로그램이 기록 중일 때 기다리는 시간

# 해시에 들어가는 항목. 바꾸면 기존 장부는 검증에 실패한다.
HASHED_FIELDS = ("seq", "time", "camera_id", "category", "event", "detail",
                 "image_name", "image_hash", "prev_hash")
COLUMNS = HASHED_FIELDS + ("hash",)

SCHEMA = """
CREATE TABLE IF NOT EXISTS blocks (
    seq        INTEGER PRIMARY KEY,
    time       TEXT    NOT NULL,
    camera_id  INTEGER NOT NULL,
    category   TEXT    NOT NULL,
    event      TEXT    NOT NULL,
    detail     TEXT    NOT NULL,
    image_name TEXT    NOT NULL,
    image_hash TEXT    NOT NULL,
    prev_hash  TEXT    NOT NULL,
    hash       TEXT    NOT NULL
)
"""


def block_hash(block):
    """블록 내용을 항상 같은 모양의 글자로 바꾼 뒤 SHA-256을 계산한다."""
    text = json.dumps({k: block[k] for k in HASHED_FIELDS},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def record_event(camera_id, category, event, detail="", image_path=None, db_path=DEFAULT_DB):
    """감지 기록 한 건을 장부에 추가하고 (블록 번호, 블록 해시)를 돌려준다.

    image_path를 주면 파일 이름과 파일 내용의 해시를 저장한다.
    사진은 검증할 때 이름으로 찾으므로, 사진 파일 이름은 서로 겹치지 않아야 한다.
    실패하면 예외가 난다. 감지 프로그램에서는 try/except 로 감싸서 감지가 멈추지 않게 한다.
    """
    if type(camera_id) is not int:
        raise TypeError("camera_id는 정수여야 합니다.")
    for name, value in (("category", category), ("event", event), ("detail", detail)):
        if not isinstance(value, str):
            raise TypeError(f"{name}는 문자열이어야 합니다.")

    image_name = image_hash = ""
    if image_path is not None:
        image_hash = file_hash(image_path)      # 파일이 없으면 여기서 예외
        image_name = Path(image_path).name

    # isolation_level=None: 트랜잭션을 직접 관리한다
    with closing(sqlite3.connect(db_path, timeout=LOCK_TIMEOUT_SEC, isolation_level=None)) as con:
        con.execute(SCHEMA)
        # 쓰기 잠금을 먼저 잡아야 두 카메라가 같은 블록 뒤에 동시에 붙지 않는다
        con.execute("BEGIN IMMEDIATE")
        try:
            last = con.execute("SELECT seq, hash FROM blocks ORDER BY seq DESC LIMIT 1").fetchone()
            seq, prev_hash = (last[0] + 1, last[1]) if last else (1, GENESIS_HASH)
            block = {
                "seq": seq,
                "time": datetime.now().isoformat(timespec="milliseconds"),
                "camera_id": camera_id,
                "category": category,
                "event": event,
                "detail": detail,
                "image_name": image_name,
                "image_hash": image_hash,
                "prev_hash": prev_hash,
            }
            block["hash"] = block_hash(block)
            con.execute(f"INSERT INTO blocks ({', '.join(COLUMNS)}) "
                        f"VALUES ({', '.join('?' * len(COLUMNS))})",
                        [block[k] for k in COLUMNS])
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    return seq, block["hash"]


def _open_readonly(db_path):
    """읽기 전용으로 연다. 파일이 없을 때 빈 장부가 새로 생기지 않는다."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=LOCK_TIMEOUT_SEC)


def read_blocks(db_path=DEFAULT_DB):
    with closing(_open_readonly(db_path)) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(f"SELECT {', '.join(COLUMNS)} FROM blocks ORDER BY seq")
        return [dict(r) for r in rows]


def head(db_path=DEFAULT_DB):
    """최신 블록의 (번호, 해시). 장부가 비어 있으면 None."""
    blocks = read_blocks(db_path)
    return (blocks[-1]["seq"], blocks[-1]["hash"]) if blocks else None


def _check_image(block, image_dir):
    """사진에 문제가 있으면 설명을, 없으면 None을 돌려준다."""
    name, expected = block["image_name"], block["image_hash"]
    if name == "" and expected == "":
        return None
    # 장부 값은 믿을 수 없으므로 사진 폴더 밖을 가리키는 이름은 열지 않는다
    if not isinstance(name, str) or name in ("", ".", "..") or any(c in name for c in "/\\:\0"):
        return "사진 이름이 올바르지 않습니다"
    path = image_dir / name
    try:
        if not path.is_file():
            return f"사진이 없습니다: {name}"
        if file_hash(path) != expected:
            return f"사진이 바뀌었습니다: {name}"
    except OSError as e:
        return f"사진을 읽을 수 없습니다: {name} ({e})"
    return None


def verify(db_path=DEFAULT_DB, image_dir=None, anchor=None):
    """장부를 검증해서 문제 목록을 돌려준다. 빈 목록이면 통과.

    anchor: 외부에 보관해 둔 (블록 번호, 해시)
    """
    image_dir = Path(image_dir) if image_dir else Path(db_path).resolve().parent / IMAGE_DIR_NAME
    try:
        blocks = read_blocks(db_path)
    except (sqlite3.Error, UnicodeError) as e:
        return [f"장부를 읽을 수 없습니다: {e}"]

    problems = []
    expected_seq, expected_prev = 1, GENESIS_HASH
    for b in blocks:
        where = f"{b['seq']}번 블록"
        # 표를 새로 만들면 번호에 글자나 빈 값도 넣을 수 있다. 계산에 쓰기 전에 확인한다
        seq_ok = type(b["seq"]) is int
        if not seq_ok:
            problems.append(f"{where}: 블록 번호의 형식이 올바르지 않습니다")
        elif b["seq"] != expected_seq:
            problems.append(f"{where}: 번호가 이어지지 않습니다 ({expected_seq}번이 와야 함)")
        if b["prev_hash"] != expected_prev:
            problems.append(f"{where}: 이전 블록과 연결이 끊겼습니다")
        try:
            hash_ok = block_hash(b) == b["hash"]
        except (TypeError, ValueError):     # 저장 값의 형식이 바뀐 경우
            hash_ok = False
        if not hash_ok:
            problems.append(f"{where}: 기록 내용과 해시가 다릅니다")
        image_problem = _check_image(b, image_dir)
        if image_problem:
            problems.append(f"{where}: {image_problem}")
        expected_seq = (b["seq"] if seq_ok else expected_seq) + 1
        expected_prev = b["hash"]

    if anchor:
        anchor_seq, anchor_hash = anchor
        found = next((b for b in blocks if b["seq"] == anchor_seq), None)
        if found is None:
            problems.append(f"외부 해시 비교: {anchor_seq}번 블록이 장부에 없습니다")
        elif found["hash"] != anchor_hash.lower():
            problems.append(f"외부 해시 비교: {anchor_seq}번 블록의 해시가 보관한 값과 다릅니다")
    return problems


def backup(dest, db_path=DEFAULT_DB):
    """SQLite 백업 기능으로 장부 사본을 만든다. 감지 중에 실행해도 된다."""
    if Path(dest).exists():
        raise FileExistsError(f"이미 있는 파일입니다: {dest}")
    with closing(_open_readonly(db_path)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)


def _parse_anchor(text):
    seq, sep, digest = text.partition(":")
    digest = digest.strip().lower()
    if not (sep and seq.isdecimal() and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)):
        raise argparse.ArgumentTypeError("'블록번호:해시64글자' 형식이어야 합니다.")
    return int(seq), digest


def main(argv=None):
    parser = argparse.ArgumentParser(description="감지 기록 위변조 탐지 장부")
    parser.add_argument("--db", default=DEFAULT_DB, help="장부 파일 (기본: ledger.db)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("verify", help="장부와 사진 검증")
    p.add_argument("--images", help="사진 폴더 (기본: 장부 옆의 violations)")
    p.add_argument("--anchor", type=_parse_anchor, help="외부에 보관한 '블록번호:해시'")
    sub.add_parser("head", help="최신 블록 번호와 해시")
    p = sub.add_parser("backup", help="장부 사본 만들기")
    p.add_argument("dest")
    args = parser.parse_args(argv)

    if not Path(args.db).is_file():
        print(f"장부 파일이 없습니다: {args.db}")
        return 1
    try:
        if args.command == "head":
            latest = head(args.db)
            print(f"{latest[0]}:{latest[1]}" if latest else "장부가 비어 있습니다.")
        elif args.command == "backup":
            backup(args.dest, args.db)
            print(f"사본 저장: {args.dest}")
        else:
            problems = verify(args.db, args.images, args.anchor)
            if problems:
                print(f"검증 실패: 문제 {len(problems)}건")
                for line in problems:
                    print("  -", line)
                return 1
            print(f"검증 통과: 블록 {len(read_blocks(args.db))}개")
            if not args.anchor:
                print("  (외부 해시와 비교하지 않아, 전체 재계산과 마지막 기록 삭제는 확인하지 못했습니다)")
    except (sqlite3.Error, OSError, UnicodeError) as e:
        print(f"오류: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
