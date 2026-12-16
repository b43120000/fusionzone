#!/usr/bin/env python3
"""Replay a FusionZone Full Replay capture with a selected native fusioncore."""
import argparse
import csv
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import tarfile
import tempfile
from bisect import bisect_right
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEVELS = {0: "SAFE", 1: "DANGER", 2: "SHUTDOWN"}
INPUTS = ("manifest.json", "events.tsv", "wide.yuv", "main.yuv", "sonar_rx.pcm",
          "sonar_tx.pcm", "preview.mp4")


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def source_hash(source):
    h = hashlib.sha256()
    for p in sorted(x for x in source.rglob("*") if x.is_file()):
        h.update(p.relative_to(source).as_posix().encode() + b"\0")
        h.update(bytes.fromhex(digest(p)))
    return h.hexdigest()


def parse_events(path):
    frames, calls, pts, pcm = {}, {}, [], {}
    offset = 0
    with path.open(encoding="utf-8-sig") as f:
        for row in f:
            c = row.rstrip("\r\n").split("\t")
            if not c[0] or c[0].startswith("#"):
                continue
            seq, kind = int(c[0]), c[1]
            if kind == "video_input" and c[2] == "0":
                key, timestamp, rotation = int(c[3]), int(c[4]), int(c[7])
                layout = tuple(map(int, c[8:18]))
                frames[key] = (timestamp, rotation, offset, layout)
                offset += sum(layout[-3:])
            elif kind == "fusion":
                calls[seq] = tuple(map(int, c[2:5]))
            elif kind == "mp4_frame":
                pts.append((int(c[2]), int(c[3]), seq))
            elif kind == "pcm_input":
                pcm[seq] = int(c[2])
    return frames, calls, pts, pcm


def render(data, out, ffmpeg, recorded_display=False, debug_candidates=False):
    import cv2
    import numpy as np

    manifest = json.loads((data / "manifest.json").read_text(encoding="utf-8-sig"))
    frames, calls, pts, pcm = parse_events(data / "events.tsv")
    if not pts or not frames:
        raise ValueError("No recorded video frame timestamps")
    time_origin = pts[0][0] - pts[0][1]
    by_frame, by_time = {}, {}
    for key, (ts, *_rest) in frames.items():
        if ts in by_time:
            raise ValueError(f"Ambiguous wide timestamp: {ts}")
        by_time[ts] = key
    render_frames = [(by_time[t], rel, seq) for t, rel, seq in pts if t in by_time]
    if not render_frames:
        raise ValueError("No exact wide YUV / MP4 timestamp matches")
    if any(a[1] >= b[1] for a, b in zip(render_frames, render_frames[1:])):
        raise ValueError("Recorded presentation timestamps do not increase")
    rotations = {frames[key][1] for key, _, _ in render_frames}
    if not rotations <= {0, 90, 180, 270}:
        raise ValueError("Unsupported rotation metadata")
    rotate = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180,
              270: cv2.ROTATE_90_COUNTERCLOCKWISE}
    # Sonar marks refer to the most recent preceding PCM event; never borrow a
    # later measurement. Keep engine and Android display decisions distinct.
    latest_sonar, prior = None, None
    recorded = replay_stats(data/"fusion.jsonl") if recorded_display else {}
    display_rows, fusion_tracks = {}, {}
    if recorded_display:
        current = replay_stats(out/"replay.jsonl")
        if current.keys() != recorded.keys() or any(
                current[seq][k] != recorded[seq][k] for seq in current for k in ("id", "safety")):
            raise ValueError("Recorded display is only for matching capture replay; core states or track IDs differ")
        if any(type(row.get("displaySafety")) is not int or row["displaySafety"] not in LEVELS
               for row in recorded.values()):
            raise ValueError("Missing or invalid recorded displaySafety")
    events = {}
    event_rows = {}
    rows = 0
    fields = ["seq", "time_s", "wide_frame_id", "main_frame_id", "track_id", "safety",
              "range_m", "metric_status", "sigma_m", "stereo_candidate_m", "sonar_peak_m", "sonar_snr_db", "event"]
    (out / "frames").mkdir()
    with (out / "replay.jsonl").open(encoding="utf-8-sig") as f, \
         (out / "summary.csv").open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=fields)
        writer.writeheader()
        for line in f:
            row = json.loads(line)
            seq = row["seq"]
            if row["kind"] == "sonar":
                peaks = row.get("detections", [])
                peak = max(peaks, key=lambda p: p["snr"], default=None)
                latest_sonar = ((row.get("measurementNs") or pcm[seq]), peak) if peak else None
                continue
            wide, main, _call_time = calls[seq]
            ts = frames[wide][0]
            metric = row.get("metric", recorded.get(seq, {}).get("metric"))
            fusion_tracks[seq] = row.get("tracks", [])
            r = row["r"] if metric is True else None
            state = LEVELS.get(row["safety"], str(row["safety"]))
            assoc = [c for c in row["candidates"]
                     if row["id"] and c["trackId"] == row["id"] and c["stereoValid"]]
            stereo = max(assoc, key=lambda c: c["inliers"])["depth"] if assoc else None
            peak = (latest_sonar[1] if latest_sonar and
                    0 <= (ts - latest_sonar[0]) <= 500_000_000 else None)
            key = row["id"], state
            event = []
            if prior is None:
                event.append("initial")
            else:
                if key[0] != prior[0]:
                    event.append("track")
                if key[1] != prior[1]:
                    event.append("safety")
            prior = key
            entry = dict(seq=seq, time_s=f"{(ts-time_origin)/1e9:.6f}",
                         wide_frame_id=wide, main_frame_id=main, track_id=row["id"], safety=state,
                         range_m=r, metric_status={True:"valid",False:"invalid",None:"not_reported"}[metric],
                         sigma_m=row["sigma"] if r is not None else None,
                         stereo_candidate_m=stereo, sonar_peak_m=peak["r"] if peak else None,
                         sonar_snr_db=peak["snr"] if peak else None, event="+".join(event))
            if recorded_display:
                display_rows[seq] = (ts, recorded[seq]["displaySafety"])
            writer.writerow(entry)
            rows += 1
            # Choose the first full replay result for this exact raw frame,
            # rather than replacing it with a later main-camera update.
            by_frame.setdefault(wide, (row, entry))
            if event:
                events.setdefault(wide, []).append(entry)
                event_rows[seq] = row

    status_by_frame = {}
    if recorded_display:
        ordered = sorted(display_rows)
        for key, rel, encode_seq in render_frames:
            ts = frames[key][0]
            pos = bisect_right(ordered, encode_seq - 1) - 1
            # Android sceneAt(): last published scene not newer than the camera frame.
            while pos >= 0 and display_rows[ordered[pos]][0] > ts:
                pos -= 1
            seq = ordered[pos] if pos >= 0 else None
            status_by_frame[key] = (rel, encode_seq, seq)

    def frame_image(raw, key, event_seq=None):
        ts, rot, off, (w, h, ys, us, up, vs, vp, ny, nu, nv) = frames[key]
        raw.seek(off)
        b = raw.read(ny + nu + nv)
        if len(b) != ny + nu + nv or w % 2 or h % 2:
            raise ValueError(f"Invalid YUV frame {key}")

        def plane(start, width, height, stride, step):
            return np.ndarray((height, width), dtype=np.uint8, buffer=b,
                              offset=start, strides=(stride, step)).ravel()

        yuv = np.concatenate((plane(0, w, h, ys, 1),
                              plane(ny, w//2, h//2, us, up),
                              plane(ny+nu, w//2, h//2, vs, vp)))
        img = cv2.cvtColor(yuv.reshape(h*3//2, w), cv2.COLOR_YUV2BGR_I420)
        if rot:
            img = cv2.rotate(img, rotate[rot])

        def orient(x, y):
            return {0: (x,y), 90: (1-y,x), 180: (1-x,1-y), 270: (y,1-x)}[rot]

        if key not in by_frame:
            lines = [f"OFFLINE  {(ts-time_origin)/1e9:.2f}s | No same-frame result"]
        else:
            row, entry = by_frame[key]
            ch, cw = img.shape[:2]
            for c in row["candidates"] if debug_candidates else ():
                l, t, r, bot = c["box"]
                p = [orient(l,t), orient(r,bot)]
                x1, x2 = sorted(min(cw-1, max(0, round(x*cw))) for x, _ in p)
                y1, y2 = sorted(min(ch-1, max(0, round(y*ch))) for _, y in p)
                col = (0,190,255) if c["trackId"] else (220,145,40)
                cv2.rectangle(img, (x1,y1), (x2,y2), col, 2)
                label = f"#{c['trackId']}" if c["trackId"] else "unassociated"
                if c["stereoValid"]:
                    label += f"  {c['depth']:.2f}m"
                cv2.putText(img, label, (x1, max(15, y1-5)), 0, .47, col, 1, cv2.LINE_AA)

            def m(x):
                return "--" if x is None else f"{x:.2f}m"

            lines = [f"OFFLINE  {entry['time_s']}s | {entry['safety']} | ID {entry['track_id']}",
                     f"Fused {m(entry['range_m'])}   Stereo {m(entry['stereo_candidate_m'])}   Sonar {m(entry['sonar_peak_m'])}"]
        if recorded_display:
            seq = event_seq if event_seq is not None else status_by_frame.get(key, (None,None,None))[2]
            level = display_rows[seq][1] if seq is not None else None
            label = LEVELS[level] if level is not None else "NO RECORDED STATE"
            core = by_frame[key][1]["safety"] if key in by_frame else "--"
            lines[0] = f"ANDROID LOG {label} | core {core}"
            if seq is not None:
                active = recorded[seq]
                r = active.get("r") if active.get("metric") is True and not active.get("rangeUncertain") else None
                distance = f"{r:.2f}m" if r is not None else "--"
                lines[1:] = [f"Fused {distance} | ID {active['id']} | Track geometry from replay"]
        else:
            seq = event_seq if event_seq is not None else (by_frame[key][1]["seq"] if key in by_frame else None)
            active = by_frame[key][0] if key in by_frame else {}
            level = active.get("safety")
        if seq is not None:
            ch, cw = img.shape[:2]
            for track in fusion_tracks.get(seq, []):
                b = track.get("box")
                if not b or len(b) != 4 or not all(-2 <= value <= 3 for value in b):
                    continue
                l, t, r, bot = b
                if l >= r or t >= bot:
                    continue
                p = [orient(l,t), orient(r,bot)]
                x1, x2 = sorted(min(cw-1,max(0,round(x*cw))) for x, _ in p)
                y1, y2 = sorted(min(ch-1,max(0,round(y*ch))) for _, y in p)
                if x1 >= x2 or y1 >= y2:
                    continue
                primary = track["id"] == active.get("id")
                grade = (level if primary else track.get("safety")) if track.get("metric") else 0
                if active.get("rangeUncertain") and grade == 2:
                    grade = 1
                color = (38,209,255) if grade == 1 else (61,59,255) if grade == 2 else (191,239,89) if primary else (255,173,73)
                cv2.rectangle(img,(x1,y1),(x2,y2),color,3 if primary else 2)
                tag = f"#{track['id']}" + (f" {track['r']:.2f}m" if track.get("metric") else " RANGE UNCONFIRMED")
                cv2.putText(img,tag,(max(3,min(x1,cw-145)),max(18,y1-6)),0,.53,color,1,cv2.LINE_AA)
        header = np.full((54, img.shape[1], 3), 26, dtype=np.uint8)
        for i, line in enumerate(lines):
            cv2.putText(header, line, (9, 20 + 22*i), 0, .46, (240,240,240), 1, cv2.LINE_AA)
        return np.vstack((header, img))

    intervals = [b[1] - a[1] for a, b in zip(render_frames, render_frames[1:])]
    fps = max(1, min(120, round(1e9 / statistics.median(intervals)))) if intervals else 30
    stamps = [rel for _, rel, _ in render_frames]
    # Resample the recorded presentation timestamps to a constant-rate MP4.
    # A missing source frame is held, never paired with a different result.
    count = 1 + round((stamps[-1]-stamps[0])*fps/1e9)
    video_part = out / "replay.partial.mp4"
    saved = set()
    status_audit = []
    with (data / "wide.yuv").open("rb") as raw, (out / "encoder.log").open("wb") as log:
        first = frame_image(raw, render_frames[0][0])
        h, w = first.shape[:2]
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-f", "rawvideo",
                   "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
                   "-an", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
                   "-preset", "fast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(video_part)]
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=log)
        try:
            last_key, image = render_frames[0][0], first
            for i in range(count):
                pos = bisect_right(stamps, stamps[0] + round(i*1e9/fps)) - 1
                key = render_frames[pos][0]
                if key != last_key:
                    image = frame_image(raw, key)
                    if image.shape != first.shape:
                        image = cv2.resize(image, (w,h), interpolation=cv2.INTER_AREA)
                    last_key = key
                proc.stdin.write(image.tobytes())
                if recorded_display:
                    rel, enc, seq = status_by_frame[key]
                    status_audit.append((i, f"{i/fps:.6f}", key, rel, enc, seq,
                        LEVELS[display_rows[seq][1]] if seq is not None else "UNAVAILABLE"))
            proc.stdin.close()
            if proc.wait() != 0:
                raise RuntimeError("FFmpeg encoding failed; see encoder.log")
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            raise
        rendered_keys = {key for key, _, _ in render_frames}
        for key, entries in events.items():
            if key not in rendered_keys:
                continue
            # If several fusion calls shared one wide frame, each PNG shows
            # that event's result rather than silently drawing the first call.
            original = by_frame[key]
            for entry in entries:
                event_row = event_rows[entry["seq"]]
                by_frame[key] = event_row, entry
                image = frame_image(raw, key, entry["seq"] if recorded_display else None)
                ok, png = cv2.imencode(".png", image)
                if not ok:
                    raise RuntimeError("PNG encoding failed")
                name = f"{entry['seq']:06d}_{entry['time_s']}s_{entry['safety']}.png"
                (out / "frames" / name).write_bytes(png.tobytes())
                saved.add(entry["seq"])
            by_frame[key] = original
    video_part.rename(out / "replay.mp4")
    if recorded_display:
        with (out/"display_frames.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(("video_frame","video_time_s","wide_frame_id","recorded_pts_ns",
                        "mp4_event_seq","display_fusion_seq","android_log_state"))
            w.writerows(status_audit)
    return dict(fusion_rows=rows, recorded_video_frames=len(pts), matched_wide_frames=len(render_frames),
                video_frames=count, fps=fps, frames_with_result=sum(key in by_frame for key, _, _ in render_frames),
                keyframes=len(saved), unmatched_keyframe_events=sum(map(len,events.values()))-len(saved),
                capture_app=manifest.get("app"))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def replay_artifact(path):
    exe = Path(path).expanduser().resolve(strict=True)
    if not exe.is_file() or (os.name == "nt" and exe.suffix.lower() != ".exe"):
        raise ValueError(f"Expected a native Full Replay executable: {exe}")
    report = {"replay_binary_sha256": digest(exe),
              "runtime_dll_sha256": {p.name: digest(p) for p in sorted(exe.parent.glob("*.dll"))}}
    sidecar = exe.parent / "artifact.json"
    if sidecar.is_file():
        saved = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        if (saved.get("schema") != 1 or saved.get("executable") != exe.name or
                saved.get("replay_binary_sha256") != report["replay_binary_sha256"] or
                saved.get("runtime_dll_sha256") != report["runtime_dll_sha256"]):
            raise ValueError(f"EXE/DLL hashes do not match artifact.json: {exe}")
        report.update(saved)
    return exe, report


def build_replay(args, algo, dest):
    if not algo or algo.startswith("-"):
        raise ValueError("Use a Git commit, tag, branch, or working-tree")
    work = algo == "working-tree"
    commit = git("rev-parse", "--verify", f"{'HEAD' if work else algo}^{{commit}}").decode().strip()
    dest.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="fz-build-") as temp:
        tmp = Path(temp)
        if work:
            source = ROOT / "fusioncore"
            status = git("status", "--porcelain", "--", "fusioncore").decode().splitlines()
        else:
            archive = tmp / "source.tar"
            with archive.open("wb") as f:
                subprocess.run(["git","-C",str(ROOT),"archive",commit,"fusioncore"], stdout=f,check=True)
            with tarfile.open(archive) as t:
                t.extractall(tmp, filter="data")
            source, status = tmp / "fusioncore", []
        fingerprint = source_hash(source)
        build = tmp / "build"
        config = ["cmake", "-S", str(source), "-B", str(build),
                  "-DFUSIONCORE_BUILD_TESTS=ON", "-DCMAKE_BUILD_TYPE=Release"]
        if args.generator:
            config += ["-G", args.generator]
        elif shutil.which("ninja") and (shutil.which("c++") or shutil.which("cl")):
            config += ["-G", "Ninja"]
        with (dest/"build.log").open("wb") as log:
            subprocess.run(config, stdout=log, stderr=subprocess.STDOUT, check=True)
            subprocess.run(["cmake","--build",str(build),"--config","Release","--target",
                            "fusioncore_full_replay","--parallel",str(args.jobs)],
                           stdout=log, stderr=subprocess.STDOUT,check=True)
        if source_hash(source) != fingerprint:
            raise RuntimeError("fusioncore changed while compiling; rerun after edits are saved")
        exe = next(build.rglob("fusioncore_full_replay.exe" if os.name == "nt" else "fusioncore_full_replay"), None)
        if exe is None:
            raise RuntimeError("CMake did not produce fusioncore_full_replay")
        cache = {}
        for line in (build/"CMakeCache.txt").read_text(encoding="utf-8", errors="replace").splitlines():
            name, _, value = line.partition("=")
            cache[name.split(":")[0]] = value
        compiler = cache.get("CMAKE_CXX_COMPILER")
        # MinGW's non-system DLLs must travel with the exe, not be picked
        # from another toolchain on PATH. Match the compiler used by CMake.
        if os.name == "nt" and compiler:
            for name in ("libgcc_s_seh-1.dll", "libgcc_s_dw2-1.dll", "libgcc_s_sjlj-1.dll",
                         "libstdc++-6.dll", "libwinpthread-1.dll"):
                dll = Path(compiler).parent / name
                if dll.is_file():
                    shutil.copy2(dll,dest/dll.name)
        shutil.copy2(exe,dest/exe.name)
    exe, report = replay_artifact(dest/exe.name)
    report.update(schema=1, executable=exe.name, algorithm=algo, commit=commit,
                  source_sha256=fingerprint, working_tree_status=status, compiler=compiler,
                  generator=cache.get("CMAKE_GENERATOR"), configuration="Release")
    write_json(dest/"artifact.json", report)
    return exe, report


def checked_capture(data):
    data = Path(data).expanduser().resolve(strict=True)
    missing = [p for p in INPUTS if not (data / p).is_file()]
    if missing:
        raise ValueError("Missing capture files: " + ", ".join(missing))
    manifest = json.loads((data / "manifest.json").read_text(encoding="utf-8-sig"))
    if manifest.get("schema") != 1 or not manifest.get("complete"):
        raise ValueError("Expected a complete Full Replay schema 1 capture")
    return data, manifest


def replay_stats(path):
    with path.open(encoding="utf-8-sig") as f:
        rows = [r for r in map(json.loads, f) if r["kind"] == "fusion"]
    if not rows or len({r["seq"] for r in rows}) != len(rows):
        raise ValueError("No fusion records or duplicate fusion sequences")
    return {r["seq"]:r for r in rows}


def compare_safety(reference, actual):
    common = reference.keys() & actual.keys()
    return {"common_calls":len(common),
            "unmatched_calls":len(reference.keys() ^ actual.keys()),
            "safety_diff":sum(reference[i]["safety"] != actual[i]["safety"] for i in common)}


def run(args, data_spec, artifact, version_id=None):
    data, manifest = checked_capture(data_spec)
    ffmpeg = shutil.which(args.ffmpeg)
    if not ffmpeg:
        raise ValueError("FFmpeg not found; add it to PATH or use --ffmpeg")
    exe, identity = artifact
    # Recheck transferred artifacts immediately before execution.
    _, observed = replay_artifact(exe)
    for k in ("replay_binary_sha256","runtime_dll_sha256"):
        if identity[k] != observed[k]:
            raise ValueError(f"Artifact changed during the batch: {exe}")
    recorded_display = args.recorded_display
    version = version_id or "{}-{}".format(
        (identity.get("commit") or "exe")[:8], identity["replay_binary_sha256"][:12])
    if recorded_display:
        version += "-android-display"
    out = data / "result" / version / stamp()
    out.mkdir(parents=True)
    report = {**identity, "status":"running", "capture":str(data), "manifest":manifest,
              "format":"FusionZone offline replay v2", "version_id":version,
              "overlay":"wide-only, native core safety, first result per wide frame; keyframes use exact event"}
    if recorded_display:
        report["display_source"] = "fusion.jsonl displaySafety, last eligible logged scene by MP4 order and wide timestamp"
    print(out, flush=True)
    try:
        report["input_sha256"] = {p:digest(data/p) for p in (*INPUTS, "fusion.jsonl") if (data/p).is_file()}
        with (out/"replay.jsonl").open("wb") as f, (out/"replay.log").open("wb") as log:
            subprocess.run([str(exe),str(data)], cwd=exe.parent, stdout=f, stderr=log,check=True)
        if (exe.parent/"build.log").exists():
            shutil.copy2(exe.parent/"build.log",out/"build.log")
        stats = replay_stats(out/"replay.jsonl")
        report["safety_counts"] = {label:sum(r["safety"]==n for r in stats.values())
                                   for n,label in LEVELS.items()}
        if (data/"fusion.jsonl").exists():
            import sys
            p = subprocess.run([sys.executable,str(ROOT/"tools"/"compare_full_replay.py"),
                                str(data/"fusion.jsonl"), str(out/"replay.jsonl")],
                               capture_output=True,text=True)
            (out/"device_comparison.txt").write_text(p.stdout+p.stderr,encoding="utf-8")
            report["device_compare_exit"] = p.returncode
            report["device_safety_comparison"] = compare_safety(replay_stats(data/"fusion.jsonl"),stats)
        if recorded_display and report.get("device_compare_exit") != 0:
            raise ValueError("Recorded display mode requires a matching core replay against the original log")
        report.update(render(data,out,ffmpeg,recorded_display,args.debug_candidates))
        report["status"] = "complete"
    except BaseException as e:
        report.update(status="failed",error=str(e))
        raise
    finally:
        write_json(out/"run.json", report)
    return out, report, stats


def batch(args, config_path):
    import re
    config_path = Path(config_path).expanduser().resolve(strict=True)
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    home = config_path.parent

    def path(p):
        return (home/Path(p).expanduser()).resolve()

    def entries(key):
        e = config[key]
        if not isinstance(e, dict) or not e:
            raise ValueError(f"{key} must be a non-empty object")
        if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", k) or
               k.endswith(".") or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", k)
               for k in e) or len({k.casefold() for k in e}) != len(e):
            raise ValueError(f"Invalid or duplicate {key} ID")
        return e

    algorithms, datasets = entries("algorithms"), entries("datasets")
    for version, spec in algorithms.items():
        if not isinstance(spec, dict) or set(spec) not in ({"algo"}, {"replay_exe"}):
            raise ValueError(f"{version} must have exactly one of algo or replay_exe")
        if not isinstance(next(iter(spec.values())),str):
            raise ValueError(f"{version} requires a string ref or exe path")
    base = config.get("baseline", next(iter(algorithms)))
    if base not in algorithms:
        raise ValueError("baseline must name an algorithm from the batch")
    output = path(config.get("report_dir","batch-results"))/stamp()
    output.mkdir(parents=True)
    fields = ["dataset","algorithm","status","commit","exe_sha256","result_dir","fusion_rows",
              "safe","danger","shutdown","device_compared_calls","device_safety_diff","device_compare_exit",
              "baseline","baseline_compared_calls","baseline_unmatched_calls","baseline_safety_diff","error"]
    rows = []
    with tempfile.TemporaryDirectory(prefix="fz-batch-") as temp:
        artifacts, errors = {}, {}
        for version, spec in algorithms.items():
            try:
                if "replay_exe" in spec:
                    artifacts[version] = replay_artifact(path(spec["replay_exe"]))
                else:
                    cache = Path(temp)/version
                    try:
                        artifacts[version] = build_replay(args,spec["algo"],cache)
                    finally:
                        if (cache/"build.log").exists():
                            shutil.copy2(cache/"build.log",output/f"{version}-build.log")
            except Exception as e:
                errors[version] = str(e)
        for dataset, capture in datasets.items():
            succeeded = {}
            for version in algorithms:
                row = dict(dataset=dataset,algorithm=version,baseline=base)
                rows.append(row)
                try:
                    if version in errors:
                        raise RuntimeError(errors[version])
                    out, report, stats = run(args,path(capture),artifacts[version],version)
                    succeeded[version] = (stats, row, report["input_sha256"])
                    device = report.get("device_safety_comparison",{})
                    row.update(status="complete",commit=report.get("commit"),
                               exe_sha256=report["replay_binary_sha256"],result_dir=out,fusion_rows=len(stats),
                               **{k.lower():v for k,v in report["safety_counts"].items()},
                               device_compared_calls=device.get("common_calls"),
                               device_safety_diff=device.get("safety_diff"),
                               device_compare_exit=report.get("device_compare_exit"))
                except Exception as e:
                    row.update(status="failed",error=str(e))
            if base in succeeded:
                baseline, _, identity = succeeded[base]
                for stats,row,input_hashes in succeeded.values():
                    if input_hashes == identity:
                        row.update({f"baseline_{k.replace('common_calls','compared_calls')}":v
                                    for k,v in compare_safety(baseline,stats).items()})
                    else:
                        row.update(status="failed", error="Capture changed during the batch; not compared")
    with (output/"matrix.csv").open("w",newline="",encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f,fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    write_json(output/"batch.json", {"config":config, "manifest_path":str(config_path),
                                     "rows":[{k:str(v) if isinstance(v,Path) else v for k,v in r.items()} for r in rows]})
    print(output/"matrix.csv",flush=True)
    return int(any(row["status"] != "complete" for row in rows))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--data", help="One Full Replay capture directory")
    mode.add_argument("--batch", help="JSON algorithm x dataset matrix")
    mode.add_argument("--build-replay", help="Build reusable EXE bundle in a new directory")
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--algo", help="working-tree (default) or a Git ref")
    choice.add_argument("--replay-exe", help="Existing Full Replay executable; skips compilation")
    p.add_argument("--debug-candidates", action="store_true", help="Also draw raw motion-candidate boxes")
    p.add_argument("--recorded-display", action="store_true",
                   help="Overlay original Android displaySafety from a matching capture log")
    p.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg executable (with libx264)")
    p.add_argument("--generator", help="CMake generator override")
    p.add_argument("--jobs", type=int, default=4)
    args = p.parse_args()
    if args.recorded_display and not args.data:
        p.error("--recorded-display requires --data")
    if args.jobs < 1:
        p.error("--jobs must be positive")
    if args.batch:
        if args.algo or args.replay_exe:
            p.error("Set algorithm selections inside --batch, not on the command line")
        return batch(args,args.batch)
    if args.build_replay:
        if args.replay_exe:
            p.error("--build-replay is for --algo, not --replay-exe")
        dest = Path(args.build_replay).expanduser().resolve()
        exe,_ = build_replay(args,args.algo or "working-tree",dest)
        print(exe)
        return 0
    checked_capture(args.data)
    if args.replay_exe:
        run(args,args.data,replay_artifact(args.replay_exe))
    else:
        with tempfile.TemporaryDirectory(prefix="fz-sim-") as temp:
            artifact = build_replay(args,args.algo or "working-tree",Path(temp)/"replay")
            run(args,args.data,artifact)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
