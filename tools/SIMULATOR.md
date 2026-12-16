# FusionZone offline simulator

Run these commands from the FusionZone root in PowerShell.

## One capture

Build from your current source (including local edits), or select a Git ref.
A ref is extracted separately without changing your current branch.

    python .\tools\simulate.py --data "C:\path\to\capture" --algo working-tree
    python .\tools\simulate.py --data "C:\path\to\capture" --algo 571720d

## Build once, run many captures

Build each version into a new directory (the tool never overwrites a bundle):

    python .\tools\simulate.py --build-replay .\build\replay-571720d --algo 571720d
    python .\tools\simulate.py --data "C:\path\to\capture" --replay-exe .\build\replay-571720d\fusioncore_full_replay.exe

Only change --data to run another capture. Keep artifact.json and any
colocated DLLs with the EXE. The metadata links the binary to its Git commit,
source fingerprint, compiler, and EXE/DLL hashes. A standalone prebuilt
Full Replay EXE without this file is supported, but its source commit is
unknown unless you packaged it; the report still records its binary hash.
External EXEs are executed locally; only use builds you trust.

## Run a matrix

Copy simulate-suite.example.json, replace the paths and save your own JSON.
Use --batch without --data, --algo or --replay-exe:

    python .\tools\simulate.py --batch .\tools\my-suite.json

Relative paths in the JSON are relative to that JSON file, not the working
directory. Each named algorithm takes either {"algo":"<git-ref>"} or
{"replay_exe":"<path-to-exe>"}. A source entry is compiled once for the
whole batch; an EXE entry skips compilation. All algorithms run on every
dataset. Select the Windows reference with "baseline"; each result row
includes the result folder, status counts, and matched-event differences
vs that reference. "report_dir" receives timestamped matrix.csv, batch.json
and build logs. A failed pair is recorded and does not stop the remaining
pairs; the batch exits nonzero if any pair failed.

## Capture and outputs

--data points to one complete Full Replay schema 1 folder with
manifest.json, events.tsv, wide.yuv, main.yuv, sonar_rx.pcm,
sonar_tx.pcm and preview.mp4. The native program validates raw stream
lengths and replays camera and microphone samples in recorded JNI order.
Playback PCM is validated; the native DSP consumes recorded RX.

Outputs are under <capture>/result/<algorithm-id>/<run-id>/:
replay.jsonl, silent replay.mp4, frames/ (event PNGs), summary.csv,
run.json (provenance, input hashes and statistics), and logs. The video
uses raw wide-camera pixels with metadata rotation and exact timestamp
matching, resampled to constant frame rate. It displays the first result
for the same wide frame and labels unmatched frames. Keyframes use the
exact event. See summary.csv and replay.jsonl for all fusion calls.

Device differences against the captured fusion.jsonl are separate from
Windows baseline differences. This is native-core replay, not Android-only
UI smoothing. Differences without separately labelled ground truth are not
false positives, false negatives, or accuracy metrics.

Requirements: Python 3.12+ with NumPy/OpenCV and FFmpeg with libx264.
Building from source also requires Git, CMake and a C++17 host compiler.
Use --ffmpeg or --generator to override the defaults. On another machine,
the EXE may require the compiler's redistributable runtime.

## Display overlays and original Android comparison

By default the simulator shows the selected algorithm's core safety state
and its output track boxes. Use `--debug-candidates` to also show raw
motion candidates, which are not confirmed tracks. Older replay binaries
that do not export track coordinates won't draw a track box.

For a matching historical algorithm and capture, add `--recorded-display`
to a single `--data` run to overlay the original log's `displaySafety`.
This mode checks that replay matches the capture's core output; do not use
it to evaluate a newer algorithm. `display_frames.csv` maps output frames to
the recorded events used by the overlay. Historical recordings do not carry
the exact HUD snapshot chosen for every MP4 frame, so this reconstruction
is not a pixel- or frame-identical copy of the Android HUD.
