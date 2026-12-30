"""Recompute the five P9 rows from the bundled receipt extracts. No simulation."""
import hashlib
import json
import math
from pathlib import Path
from statistics import median

root = Path(__file__).resolve().parent / "docs"
table = (root / "RESULTS.md").read_text(encoding="utf-8")
raw = (root / "pairs.json").read_bytes()
if hashlib.sha256(raw).hexdigest() != "9c41f53a0d4a63efa4d9183524805a27ccc3e389a54cf223f1bebafd4c87925e":
    raise ValueError("timing extract changed")
data = json.loads(raw)
cases = dict(agg="聚合状态更新", tiny="Tiny TPU 4×4", mem="同步存储器",
             evgrp="Event 交换", evsvc="Event 服务")


def read_pairs(job, skip, count):
    batch = data[job]
    if batch["job"] != job or batch["samples"].keys() != cases.keys():
        raise ValueError(job)
    result = {}
    for case, rows in batch["samples"].items():
        if len(rows) != skip + count or any(len(row) != 4 or
                any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in row)
                for row in rows):
            raise ValueError((job, case))
        d, ns, dp, gp = zip(*rows[skip:], strict=True)
        g = [v / 1e6 for v in ns]
        ratio = median(y/x for x, y in zip(d, g, strict=True))
        result[case] = median(d), median(g), ratio
        print(job, case, "process ms (direct, GEM)", round(median(dp)/1e6, 3), round(median(gp)/1e6, 3))
    return result


one = read_pairs("8094", 2, 9)
two = read_pairs("8097", 1, 5)
for key, label in cases.items():
    line, = [row for row in table.splitlines() if row.startswith(f"| {label} |")]
    cells = [s.strip().replace("**", "") for s in line.split("|")[2:-1]]
    d, g, ratio = one[key]
    expected = [f"{d:.3f}", f"{g:.3f}", f"{ratio:.3f}×", f"{two[key][2]:.3f}×"]
    if cells != expected:
        raise ValueError((label, cells, expected))
    print(key, *[s.replace("×", "x") for s in cells])
print("TABLE_OK 5 rows, 20 values, 70 measured pairs")
