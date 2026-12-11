# Readable video evidence

Keep raw recordings and traces as the evidence of record. Deliver a **RETIMED
REVIEW** copy for humans: long unchanged intervals run at 8x after two seconds,
brief scenes are held for at least 2.5 seconds, and the final frame is held for
four seconds. Each segment has a visible source-range / speed / hold caption.
The JSON timestamp map gives source and output intervals and the raw SHA256.
Audio is omitted from the derivative; consult the raw recording for audio.

## Run offline (no device access)

Requires Python 3, ffmpeg with libx264/drawtext, and ffprobe:

```
python3 scripts/video-review.py results/raw.webm --out results/raw-review
python3 scripts/video-review.py results/raw.webm --out results/marked-review --markers results/changes.json
python3 tests/unit/test_video_review.py
```

Markers are a JSON array of **source-relative seconds**, for example
`[0, 3.2, 20.5]`. Mark the visible state changes, including failures and retries.
Explicit markers are preferred for subtle UI messages, clocks/spinners, and
physical-router LED/fault transitions. Automatic full-frame scene detection is
only a fallback: it can miss a small but important change or overreact to motion.
It is not a semantic understanding of the recording. Review its output.

`scripts/record-portal-video.mjs` now produces a sibling `.review` artifact
folder automatically after each raw capture closes. `VIDEO_REVIEW=0` explicitly
disables this. Rendering errors preserve the raw recording and fail the command.
That existing recorder uses mocked API data: its video is not hardware evidence.
Other physical-router captures can use the offline command above; no hardware
runner timing, sleeps, test assertions, or network behaviour is modified.

## Safety and evidence limits

- Output must be a new directory. No input or existing output is overwritten.
- Static intervals are accelerated, not removed from the timestamp map. Output
  frame-rate conversion can omit short-lived pixels: use the raw trace/video
  to assess transient faults and latency, never the derivative alone.
- All recordings remain local. The existing provider privacy/publish gate still
  applies. Neither source nor derivative is uploaded by this utility.
- Render is bounded to 500 segments and 600 seconds per ffmpeg invocation.
  Long noisy recordings should use curated semantic markers, not silent cuts.
- Review final and changed states before sharing. A visible receipt heading is
  not proof of accepted payment/vote; assert the actual terminal outcome.
- Multi-camera/context recordings need aligned recording-start timestamps;
  processing separate streams does not synchronize them.

## Agent convention

When asked for video proof, provide the paced review copy plus a reference to
unchanged raw evidence and its test result. Do not edit away failure, add fake
success text, alter the real test timings, or publish private lab identifiers.
This document is the project-local adoption point for the cross-project
`readable-test-videos` policy; no Hermes-specific configuration is required.

## Verification scope

Unit tests exercise timeline coverage, validation, overwrite prevention and
an actual ffmpeg synthetic fixture render with input SHA256 preservation.
Synthetic clips validate the renderer, not a physical router. The existing
portal recorder integration must additionally be exercised in an environment
with its portal checkout and Playwright installed. No live router execution is
implied by offline renderer tests.
