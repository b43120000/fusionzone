# FusionZone: Real-Time Multi-Sensor Fusion for Motion Detection and Tracking

*Dual RGB Cameras + Acoustic Sonar on Android*

## 1. Demo: crossing the near field and walking away

**Downloads:** [Android live recording][live] · [Windows offline replay][replay] · [Agent-led walkthrough](#5-agent-led-walkthrough)

### Android: on-device recording

https://github.com/user-attachments/assets/378f56c7-1c80-403d-affe-eee292a2fd20

### Windows: offline replay of the same capture

https://github.com/user-attachments/assets/5c369925-10e9-4fc0-a86d-8180464ffd87

A person crosses in front of the phone, enters the proximity warning area, then walks away. The Android video shows the on-device tracking box and warning banner. The Windows video reprocesses the **same captured camera and sonar inputs** with checkpoint `380110d` and draws its own track and warning output.

| Time (approx.) | What to look for in the Android recording |
| --- | --- |
| 0:03 | The person crosses the near field. The phone draws a yellow track box and displays **DANGER**. |
| 0:09 | The person turns and moves away. The phone shows a red track box and **SHUTDOWN**. |
| 0:17 | The person is farther away and the banner steps down to **DANGER**. |
| 0:23–0:29 | The person moves across the far side, then back toward the right edge. The display goes through **FOREGROUND UNVERIFIED** and later shows **DANGER** again. |

The timestamps describe what the phone displayed, not surveyed distances or proof that each warning was correct. At about 0:17, the Windows replay already shows **SAFE** while the phone still shows **DANGER**. The replay uses a different core build from the capture-time build, and its overlay is separate from the Android HUD. There were **605 core-state differences in 1,370 aligned fusion events** for these versions on this capture. That is a regression comparison, not a false-alarm count.

> FusionZone is an Android research prototype. **SHUTDOWN** and `speedScale` are software outputs; this demo does not control a robot or provide a safety-rated stop.

## 2. Android APK and controls

[Download the FusionZone 0.4.2 arm64 debug APK][apk] · [All demo assets and checksums][release]

Install the APK on an arm64 Android phone and grant Camera and Microphone permissions. Dual-camera operation was tested on a **Pixel 10 Pro Fold**. Android version and CPU compatibility alone do not guarantee that another phone exposes the needed simultaneous rear camera streams or suitable acoustic response. This is a debug-signed demo. If it cannot update an existing install because the signatures differ, export any captures you want to keep before deciding whether to uninstall.

| Control | What it does |
| --- | --- |
| **View** | Cycles **Fused 3D → Raw Wide → Raw Main**. It switches the preview; it does not turn the other camera off. |
| **Sonar** | Toggles active acoustic ranging. Depending on echoes and tracking evidence, range can be uncertain or unavailable. |
| **Reset BG** | Relearns the stationary background. Keep the scene clear during the three-second countdown. |
| **More → Record MP4 + Log** | Saves the Android UI recording and a separate log for review. |
| **More → Full Replay: MP4 + Log + Raw** | Saves a complete, up-to-30-second replay package. This is the mode to use when you want to rerun the algorithm. |
| **More → 5 s timer: Reset BG before recording** | Counts down, resets the background, then starts recording. Without the timer, keep the scene clear for the first three seconds of a Full Replay capture. |
| **More → Sonar Test (raw diagnostic)** | Select or enter a reference distance, clear the scene, and tap **Start & save**. Put the reflector at the measured distance, then tap **Target ready** to mark the start of target statistics. Read mic peak, range peak, radial velocity, SNR and the range plot. Tap **Stop** to save. The typed reference is not a sensor measurement. |

![Main screen, with the camera preview hidden for privacy](assets/android-ui-20261217/fusionzone-main.png)

[More / recording controls](assets/android-ui-20261217/fusionzone-more.png) · [Sonar diagnostics](assets/android-ui-20261217/fusionzone-sonar-test.png)

### How the pipeline works

| Layer | Implementation and output |
| --- | --- |
| Capture and synchronization | Camera2 acquires ultrawide and main YUV frames, with timestamps and lens geometry. Android records 48 kHz PCM for active sonar. A thin JNI bridge passes the data to the C++17 core. AF telemetry is diagnostic, not a distance input. |
| Vision and geometry | Background and motion filtering proposes foreground candidates. Lens geometry and alignment map views; deterministic epipolar matching selects stereo correspondences and estimates depth. Depth-guided stitching is a preview mode, separate from the warning decision. Optical-axis depth `Z` and straight-line range `R` are distinct. |
| Acoustic ranging | Dual-slope FMCW chirps in the 19–21.5 kHz band, matched-filter sync, dechirping and clutter rejection estimate range and radial velocity. Sonar alone does not provide an angle or identify a person. |
| Tracking and warning | The core associates observations across up to six tracks and estimates 3D position and velocity with an EKF. It reports range, radial speed, uncertainty, time to contact when meaningful, and proximity state. A separate Android display guard can alter the banner. The nominal near-zone rules use 1 m for entry into SHUTDOWN and 1.5 m for its retreat threshold; 2 m is the nominal danger boundary. Evidence, uncertainty and hysteresis can affect when a transition is shown. |
| Recording and validation | The app records native input order, raw camera/audio samples and original decisions. Windows reruns the shared native core, with a Python wrapper for annotated video, per-event outputs and batch comparisons. Quantitative ground-truth evaluation is separate from replay parity. |

The demo follows a person, but motion, depth, sonar and track association are the inputs to its proximity decision. It is not a guarantee of person classification or universal detection.

## 3. Recompute a capture on Windows

### One-command Windows demo

1. [Download the Windows x64 replay kit][replay-kit] and extract the entire ZIP to a writable folder. Open PowerShell in the extracted `FusionZone-Replay-380110d` folder.
2. Run:

   ```powershell
   py -3 .\run_demo.py
   ```

Use `python .\run_demo.py` if your installation does not have the `py` launcher. This needs 64-bit Python 3.12 or newer (3.12–3.14 recommended) and internet access the first time to install pinned dependencies in a local environment. No compiler, Android phone, or separate FFmpeg installation is needed. After the dependencies are installed, you can run offline.

The kit includes [`simulate.py`](https://github.com/b43120000/fusionzone/blob/main/tools/simulate.py), the ready-to-run `380110d` C++ core, and six seconds of **synthetic dual-camera YUV and sonar PCM** with synchronized events. The command prints where to find `replay.mp4`, `summary.csv`, `replay.jsonl`, and `run.json`. The bundled EXE processed **144 fusion events and 71 PCM blocks** with **80 SAFE, 18 DANGER and 46 SHUTDOWN** outputs. These are reference outputs for this synthetic fixture, not physical accuracy or safety metrics. The fixture is not the outdoor clip shown above and contains no real camera footage or microphone recordings.

Already have `simulate.py`, Python dependencies and FFmpeg? [Download the Windows x64 replay EXE][replay-exe] or reuse the EXE from the ZIP. For best provenance keep `bin/artifact.json` next to it; the kit also records hashes for its contents. To use your own complete capture with the EXE from the kit:

```powershell
python .\tools\simulate.py --data "C:\path\to\capture" --replay-exe .\bin\fusioncore_full_replay.exe
```

### Recompute a phone capture from source

1. On the phone, choose **More → Full Replay: MP4 + Log + Raw**. Leave at least **1.4 GB** free and wait for **Full Replay complete** after recording. Copy the entire `Download/FusionZone/FusionZone_Replay_<timestamp>/` folder to Windows.
2. Check for `manifest.json`, `events.tsv`, `wide.yuv`, `main.yuv`, `sonar_rx.pcm`, `sonar_tx.pcm` and `preview.mp4`. Keep `fusion.jsonl` for comparison against Android. Set `--data` to the capture folder itself, not its parent or the `result` directory.
3. Run the following from a **FusionZone source checkout**. The two downloadable MP4s are viewing examples; they cannot substitute for the Full Replay package. Original demo RAW and logs are not distributed with this release.

```powershell
$data = 'C:\path\to\acrossnear2far'
python .\tools\simulate.py --data "$data" --algo 380110d
```

Use `--algo working-tree` instead of the commit to test local edits. To reuse a trusted compiled core, use `--replay-exe` instead of `--algo`:

```powershell
python .\tools\simulate.py --build-replay .\build\replay-380110d --algo 380110d
python .\tools\simulate.py --data "$data" --replay-exe .\build\replay-380110d\fusioncore_full_replay.exe
```

Keep `artifact.json` and any bundled dependencies alongside the EXE. For batch A/B testing, copy `tools/simulate-suite.example.json`, set named datasets and algorithms, then run `python .\tools\simulate.py --batch .\tools\my-suite.json`.

Every run writes a new `<capture>/result/<algorithm-id>/<run-id>/` folder. Start with `replay.mp4` for the track and warning overlay, `summary.csv` for event-level inspection, and `run.json` for input hashes and build provenance. Use `replay.jsonl` for detailed comparison. The core consumes recorded camera/PCM events in their saved order. The MP4 is for viewing, not the input for fusion.

For a reproducibility check, replay the **same capture with the capture-time algorithm build**, then compare matched events against its Android log. For an algorithm change, hold the capture fixed and change only the build. A historical validation run matched **3,964 core warning states across three captures** using the capture-matched core. This establishes reproducibility for those captures, not metre-level accuracy, identical floating-point bits, or pixel-identical Android overlays.

## 4. Environment and deployment

- **APK only:** arm64 Android, minimum API 29 per the manifest. For USB installation with Android Platform Tools, authorize the device and run `adb install -r .\FusionZone-0.4.2-arm64-debug.apk`. The tested device is the Pixel 10 Pro Fold.
- **Build Android from source:** obtain a FusionZone checkout, open it in Android Studio or configure Android SDK discovery locally. The tested configuration uses JDK 17 or a compatible newer Gradle JDK, Gradle wrapper 9.1.0, Android Gradle Plugin 9.0.1, SDK Platform 36 (target 35), NDK 28.2.13676358 and Android CMake 3.22.1. From the project root run `.\gradlew.bat :app:assembleDebug`; the output is `app/build/outputs/apk/debug/app-debug.apk`. A first build may need network access to fetch dependencies. Do not share machine-specific SDK paths or signing keys.
- **Windows replay:** use Python 3.12+, NumPy, OpenCV and FFmpeg with the `libx264` encoder. To build the native replay EXE from a Git ref or local code, also install Git, CMake and a C++17 compiler (for example, the MSVC toolchain with a Windows SDK); launch PowerShell with the compiler available. For Python dependencies run `python -m pip install numpy opencv-python`; verify FFmpeg with `ffmpeg -hide_banner -encoders | Select-String libx264`. The APK and the Windows replay EXE are different artifacts.
- **Source and data access:** this release supplies the APK, two videos, a runnable Windows replay kit with synthetic data, and documentation. Obtain the full Android or C++ source checkout and any real Full Replay captures separately. Do not infer the capture-time algorithm from the APK version name alone; use the binary identity or recorded provenance.

## 5. Agent-led walkthrough

**You can ask an agent to review the demo and introduce it to you.** Give it this README and both videos if it cannot open the release assets. Suggested prompt:

> Walk me through FusionZone. Start with the Android clip at about 0:03, 0:09 and 0:17. What is the person doing, what does the warning show, and what can I actually conclude? Compare the Windows replay at the corresponding moments. Then ask whether I want to install the APK, capture my own data, or rerun an existing Full Replay package, and give me only the steps for that choice. If you cannot view either clip, say so and use the documented timeline rather than inventing observations.

Useful follow-up questions: **What contributes to range: stereo or sonar?** **Which recording option saves the inputs for recomputation?** **How do I tell a changed algorithm from a false alarm?** **What do I need to run this on another phone or PC?**

[live]: https://github.com/b43120000/fusionzone/releases/download/demo-0.4.2-380110d/acrossnear2far-android-live.mp4
[replay]: https://github.com/b43120000/fusionzone/releases/download/demo-0.4.2-380110d/acrossnear2far-windows-replay-380110d.mp4
[apk]: https://github.com/b43120000/fusionzone/releases/download/demo-0.4.2-380110d/FusionZone-0.4.2-arm64-debug.apk
[release]: https://github.com/b43120000/fusionzone/releases/tag/demo-0.4.2-380110d
[replay-kit]: https://github.com/b43120000/fusionzone/releases/download/demo-0.4.2-380110d/FusionZone-Replay-380110d-Windows-x64.zip
[replay-exe]: https://github.com/b43120000/fusionzone/releases/download/demo-0.4.2-380110d/fusioncore_full_replay.exe
