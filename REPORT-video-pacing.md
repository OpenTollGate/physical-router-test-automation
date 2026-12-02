# REPORT — offline video pacing for review clips

PR branch: pr/playwright-video-pacing, based on upstream/main 530aa43.

## What was built

`lib/video_pacing.py` (shared library) and `scripts/video-pace.py` (CLI).

- Frame sampling at `--sample-fps` -> per-interval classification
  `static` / `minor` / `change` from mean luminance delta + changed-area ratio.
- Plan: static sped up (`--static-speed`, default 8x), `change` at real time,
  `minor` at real time then frozen out to `--hold` (default 2.5 s).
- Blink absorption: a `minor` interval < 0.25 s is folded into the adjacent
  wait instead of becoming its own scene. The fold appears in the map as one
  longer `static` segment, so nothing disappears silently. A `change` (hard
  cut) is never folded, even when it is one frame.
- `build_plan` refuses a non-contiguous source timeline (a gap would silently
  drop frames).
- Encode: one ffmpeg pass, `trim`+`setpts`+`tpad`+`concat`, `-an`, libx264.
- `validate_paths` refuses input==output, an existing output, a bad
  extension, a missing input. `validate_options` bounds every option.
- Source is hashed before and after the encode; a changed hash is an error.
- Emits `<out>.timestamps.json`: per-segment source_start/end_ms,
  output_start/end_ms, speed, hold_ms; source sha256; `edited: true`;
  `not_performance_evidence`; optional markers.
- `parse_marker_log` / `map_markers`: `[12.5s] MARK label`, `12.5 MARK label`,
  `== marker: label ==`, `MARK: label`. An untimed marker is reported as
  `output_ms: null` + `clamped: true` — never pinned to a guessed time.
- `retime_narration()` maps film-lane `{start,end,say}` entries onto the edited
  timeline, keeps the original source span, and marks out-of-range lines
  `dropped: true` instead of dropping them silently.
- Optional burn-in label marks the clip as edited (`--no-overlay` to skip).

## Evidence (real encode, real clip)

Source: `/data/storage/reports/av-verify-final/video/side-by-side.mp4`
(`evidence/video-pacing/demo-run.log`).

```
paced side-by-side.mp4: 64.1s -> 15.8s (5 segments, 2 changed)
src_hash_unchanged True 8849c8f33cdaa0f3b5ed27389bce4a1af04133c53ea9a4aa0a73d1e508598f6a
segments: static 0.00-10.33 -> 1.72s | minor 10.33-10.67 -> 2.50s
          static 10.67-51.83 -> 6.86s | minor 51.83-52.17 -> 2.50s
          static 52.17-64.08 -> 1.99s
output decodes: duration 15.750000, 32 frames grabbed at 2 fps
```

Both 0.34 s changed states were held to 2.5 s of screen time. The source SHA256
is identical before and after. Demo clip and its map:
`evidence/video-pacing/side-by-side-paced.mp4` (+ `.timestamps.json`).

Synthetic-clip tests additionally assert the raw hash is unchanged, the output
decodes via ffprobe, and the map's segments are contiguous and cover
0..source_duration.

## Tests

- `tests/unit/test_video_pacing.py`: 20 tests, RED observed first
  (`ImportError: cannot import name 'video_pacing'`), then green.
- Coverage of `lib/video_pacing.py`: **90%** (349 statements, 36 missed).
- Full offline suite `python3 -m pytest tests/unit/ --no-deploy -q`:
  **1263 passed, 8 skipped, 3 xfailed, 1 failed** — see blockers.

## Blockers / not done (honest)

1. **`tests/unit/test_conwrt_deploy.py` cannot be collected on Python 3.11**
   (`SyntaxError: f-string expression part cannot include a backslash`). It is
   identical to upstream/main; I did not touch it. Pre-existing.
2. **`test_serial_console_importable.py::test_module_compiles[meshlink-lab.py]`
   fails** for the same f-string reason in `scripts/meshlink-lab.py` — also
   upstream, also untouched.
3. **AGENTS.md was NOT updated.** The write was blocked by the agent-instruction
   file guard (approval prompt timed out). The reusable-command guidance and the
   "edited timing is not performance evidence" rule therefore live only in
   `docs/film-lane.md` for now. This is the one required deliverable I could not
   land; it needs an operator-approved edit.
4. **No other repository adopted this.** Only this repo ships it; the docs say so.
5. Audio is dropped by design; detection is a heuristic (see docs limitations).

## Reproduction

```sh
python3 -m pytest tests/unit/test_video_pacing.py --no-deploy -q
python3 -m coverage run --source=lib.video_pacing -m pytest \
    tests/unit/test_video_pacing.py --no-deploy -q && python3 -m coverage report
python3 scripts/video-pace.py /data/storage/reports/av-verify-final/video/side-by-side.mp4 \
    --out /tmp/paced.mp4 --static-speed 6 --hold 2.5 --dry-run
```
