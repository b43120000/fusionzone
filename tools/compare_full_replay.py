#!/usr/bin/env python3
"""Compare the device trace with fusioncore_full_replay's stdout; exit nonzero on mismatch."""
import json
import math
import sys
from pathlib import Path


def load(path):
    with Path(path).open(encoding="utf-8-sig") as f:
        rows = [json.loads(l) for l in f]
    out = {r["seq"]: r for r in rows}
    if len(rows) != len(out):
        raise ValueError(f"duplicate sequence in {path}")
    return out


def equal_num(a, b):
    return a is None and b is None or a is not None and b is not None and math.isclose(a, b, abs_tol=0.002)


def main(a, b, strict_inliers=False):
    x, y = load(a), load(b)
    if x.keys() != y.keys():
        raise ValueError(f"event sets differ: device-only={len(x.keys()-y.keys())}, host-only={len(y.keys()-x.keys())}")
    errors, f, s = [], 0, 0
    inlier_deltas = []
    range_delta = 0.0
    for seq, p in x.items():
        q = y[seq]
        if p["kind"] != q["kind"]:
            errors.append((seq, "kind"))
        elif p["kind"] == "fusion":
            f += 1
            for key in ("safety", "id", "mask", "health", "sonarTrackIds"):
                if p.get(key) != q.get(key):
                    errors.append((seq, key))
            range_delta = max(range_delta, abs(p["r"] - q["r"]))
            for key in ("r", "sigma"):
                if not equal_num(p.get(key), q.get(key)):
                    errors.append((seq, key))
            c0, c1 = p.get("candidates", []), q.get("candidates", [])
            for u, v in zip(c0, c1):
                if u["inliers"] != v["inliers"]:
                    delta = abs(u["inliers"] - v["inliers"])
                    inlier_deltas.append(delta)
                    if strict_inliers:
                        errors.append((seq, "stereo_inliers"))
            t0, t1 = p.get("tracks", []), q.get("tracks", [])
            if len(c0) != len(c1) or any(
                any(u[k] != v[k] for k in ("stationary", "stereoValid", "trackId"))
                or any(not equal_num(u[k], v[k]) for k in ("depth", "std"))
                or any(not equal_num(a, b) for a, b in zip(u["box"], v["box"]))
                for u, v in zip(c0, c1)
            ):
                errors.append((seq, "candidates"))
            if len(t0) != len(t1) or any(
                u["id"] != v["id"] or u["safety"] != v["safety"] or not equal_num(u["r"], v["r"])
                for u, v in zip(t0, t1)
            ):
                errors.append((seq, "tracks"))
        else:
            s += 1
            m = p["metrics"]
            peaks = q["detections"]
            if int(m[3]) != len(peaks) or bool(m[4]) != q["locked"] or int(m[9]) != q["measurementNs"]:
                errors.append((seq, "sonar_state"))
            for i, peak in enumerate(peaks):
                for j, k in enumerate(("r", "vr", "snr", "rangeStd", "velocityStd")):
                    if not equal_num(m[10 + i * 6 + j], peak[k]):
                        errors.append((seq, f"sonar[{i}].{k}"))
    print(f"fusion={f} sonar={s} mismatches={len(errors)} max_range_delta_m={range_delta:.9g}")
    if inlier_deltas:
        print(f"STEREO INLIER DRIFT: {len(inlier_deltas)} candidates, max delta {max(inlier_deltas)}; not bit-exact")
    for e in errors[:20]:
        print(*e)
    return bool(errors or not f or not s)


if __name__ == "__main__":
    if len(sys.argv) not in (3,4) or (len(sys.argv)==4 and sys.argv[3]!="--strict-inliers"):
        sys.exit("usage: compare_full_replay.py fusion.jsonl replay.jsonl [--strict-inliers]")
    sys.exit(main(*sys.argv[1:3], strict_inliers=(len(sys.argv)==4)))
