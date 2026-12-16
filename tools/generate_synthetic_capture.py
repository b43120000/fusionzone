"""Generate a privacy-safe, deterministic FusionZone Full Replay schema 1 test case."""
import argparse
import json
import subprocess
from contextlib import ExitStack
from pathlib import Path

import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True)
    w, h, fps, n_frames = 640, 480, 24, 144
    rate, period, half, origin = 48000, 4096, 2048, 1_000_000_000
    blocks = (n_frames * rate // fps + period - 1) // period

    def position(t):
        z = np.interp(t, [0, 0.85, 1.2, 2.7, 3.25, 5.15, 6], [1.9, 1.9, 1.75, 0.68, 0.70, 2.32, 2.32])
        x = np.interp(t, [0, 0.85, 2.7, 4, 5.15, 6], [-0.31, -0.31, -0.03, 0.09, 0.37, 0.54])
        return x, z

    t = np.arange(half) / rate
    slope = 2500 * rate / half
    tx = np.rint(32767 * 0.9 * np.cos(2 * np.pi * np.concatenate(
        (19000 * t + 0.5 * slope * t**2, 21500 * t - 0.5 * slope * t**2)))).astype("<i2")
    tx.tofile(out / "sonar_tx.pcm")
    idx = np.arange(blocks * period)
    sec = idx / rate
    x, z = position(sec)

    def waveform(i):
        j = np.floor(i).astype(int)
        a = i - j
        return (1.0 - a) * tx[j % period] + a * tx[(j + 1) % period]

    src = idx - 48
    rx = (0.35 * waveform(src) + 0.10 * waveform(src - 2 * 1.20 * rate / 343)
          + (0.85 <= sec) * (sec < 5.4) * 0.07
          * waveform(src - 2 * np.hypot(x, z) * rate / 343))
    np.rint(rx).clip(-32767, 32767).astype("<i2").tofile(out / "sonar_rx.pcm")

    # Rectified synthetic cameras with different focal lengths. Main is the
    # world origin. Wide is 50 mm to its left. No real lens metadata is used.
    yy, xx = np.ogrid[:h, :w]
    cameras = [(285, -0.050), (430, 0.0)]
    uv = bytes([128]) * (w * h // 4)
    rows = ["# Synthetic FusionZone Full Replay v1; no camera or microphone recording"]

    def event(*f):
        rows.append("\t".join(map(str, (len(rows), *f))))

    def lens_str(f, origin_x):
        return f"{w} {h} {w} {h} {f} {f} {w / 2} {h / 2} 0 1 0 0 0 0 0 0 0 0 0 1 {origin_x} 0 0"

    event("pcm_tx", rate, 24000, 0.3, 0, len(tx))
    event("reset_bg", origin)
    event("lenses", *(lens_str(*camera) for camera in cameras))
    command = [args.ffmpeg, "-hide_banner", "-loglevel", "error", "-n",
               "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}",
               "-r", str(fps), "-i", "pipe:0", "-an", "-c:v", "libx264",
               "-pix_fmt", "yuv420p", str(out / "preview.mp4")]
    with ExitStack() as stack:
        files = [stack.enter_context((out / name).open("wb")) for name in ("wide.yuv", "main.yuv")]
        process = stack.enter_context(subprocess.Popen(command, stdin=subprocess.PIPE))
        stack.enter_context(process.stdin)
        block = 0
        for i in range(n_frames):
            ns = origin + (i * 1_000_000_000) // fps
            # Feed samples only when the entire input block has arrived.
            while block < blocks and (block + 1) * period * fps <= i * rate:
                event("pcm_input", origin + block * period * 1_000_000_000 // rate,
                      period, "SYNTHETIC", 0, -1, 0, 0)
                block += 1
            time = i / fps
            x, z = position(time)
            for cam, (f, ox) in enumerate(cameras):
                sx, sy = (xx - w / 2) / f, (yy - h / 2) / f
                image = 100 + 30 * np.sin((ox + sx * 5.0) * 4.0) * np.cos(sy * 5.0 * 4.0)
                if 0.85 <= time < 5.4:
                    fx, fy = ox + sx * z - x, sy * z
                    pattern = (135 + 45 * np.sin(fx * 140 + fy * 110) +
                               35 * np.cos(fx * 290 - fy * 210) +
                               25 * np.sin(fx * 95 + 3 * fx * fy * 1200) +
                               20 * np.cos(fy * 370 + fx**2 * 900))
                    image = np.where((np.abs(fx) <= 0.22) & (np.abs(fy) <= 0.26), pattern, image)
                y = image.clip(25, 250).astype(np.uint8).tobytes()
                files[cam].write(y + uv + uv)
                event("video_input", cam, i * 2 + cam + 1, ns, ns, 0, 0, w, h, w,
                      w // 2, 1, w // 2, 1, len(y), len(uv), len(uv))
                if cam == 0:
                    process.stdin.write(y)
            event("fusion", i * 2 + 1, i * 2 + 2, ns, 0)
            event("mp4_frame", ns, ns - origin)
        while block < blocks:
            event("pcm_input", origin + block * period * 1_000_000_000 // rate,
                  period, "SYNTHETIC", 0, -1, 0, 0)
            block += 1
        process.stdin.close()
        if process.wait() != 0:
            raise RuntimeError("Cannot encode preview")
    (out / "events.tsv").write_text("\n".join(rows) + "\n", encoding="ascii")
    manifest = dict(schema=1, complete=True, source="synthetic", model="virtual rectified dual RGB", issues=[],
                    startBootNs=origin, wideFrames=n_frames, mainFrames=n_frames, pcmBlocks=blocks,
                    txBuffers=1, fusionCalls=n_frames, droppedEvents=0, mp4Frames=n_frames, pcmFormat="S16_LE")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
