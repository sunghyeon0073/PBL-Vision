"""벤치마크 결과 비교 — baseline vs optimized

실행:
    python -m benchmarks.compare baseline optimized
결과: benchmarks/results/comparison_<a>_vs_<b>.csv + 콘솔 표
"""
import csv
import sys
from pathlib import Path

from benchmarks.common import RESULTS_DIR, load_results


def main():
    if len(sys.argv) < 3:
        print("사용법: python -m benchmarks.compare <tagA> <tagB>")
        return 1
    a_tag, b_tag = sys.argv[1], sys.argv[2]
    a, b = load_results(a_tag), load_results(b_tag)
    if not a or not b:
        print("결과 파일이 없습니다. 먼저 run_benchmarks를 실행하세요.")
        return 1

    ra, rb = a["results"], b["results"]
    names = sorted(set(ra) | set(rb))
    rows = []
    print(f"{'benchmark':<26}{'A mean':>10}{'B mean':>10}{'개선율':>10}  비고")
    for n in names:
        xa, xb = ra.get(n), rb.get(n)
        if not xa or not xb or xa.get("status") != "ok" or xb.get("status") != "ok":
            note = (xa or xb or {}).get("note", "")
            print(f"{n:<26}{'-':>10}{'-':>10}{'-':>10}  skipped ({note})")
            continue
        ma, mb = xa["mean_ms"], xb["mean_ms"]
        gain = (ma - mb) / ma * 100 if ma else 0.0
        rows.append({"name": n, "a_mean_ms": ma, "b_mean_ms": mb,
                     "improvement_pct": gain,
                     "a_p95": xa["p95_ms"], "b_p95": xb["p95_ms"],
                     "a_fps": xa["fps"], "b_fps": xb["fps"],
                     "kind": xa.get("kind", "")})
        print(f"{n:<26}{ma:>10.3f}{mb:>10.3f}{gain:>9.1f}%  {xa.get('kind','')}")

    out = RESULTS_DIR / f"comparison_{a_tag}_vs_{b_tag}.csv"
    with open(out, "w", newline="", encoding="utf-8-sig") as fp:
        w = csv.DictWriter(fp, fieldnames=list(rows[0].keys()) if rows else
                           ["name", "a_mean_ms", "b_mean_ms", "improvement_pct"])
        w.writeheader()
        w.writerows(rows)
    print(f"\n저장: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
