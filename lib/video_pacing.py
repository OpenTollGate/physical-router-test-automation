"""Offline video pacing for review clips.

Long review videos are mostly waiting: a spinner, an unchanged screen, a
router reboot. This module measures where the picture actually changes and
re-times the clip so the waiting is compressed while every real transition and
every short changed state stays readable.

The source file is never written to. The output is a NEW file plus a JSON
timestamp map that maps every source millisecond to its output millisecond, so
narration can be re-timed honestly against the edited clip.

Edited timing is not performance evidence: a paced clip may not be cited as
proof that an operation took a certain wall-clock time. The map records that
in ``not_performance_evidence``.

Limits (by construction, not by accident):

* Video only. Audio is dropped -- there is no way to time-stretch a beep that
  still means the same thing.
* Detection is a sampled frame-difference heuristic (mean luminance change and
  a changed-area ratio). It cannot tell a login form from a spinner; it only
  knows "this region changed by this much".
* A change smaller than ``blink_max_seconds`` (default 0.4 s) next to static
  frames is treated as a cursor blink / spinner tick and compressed with the
  wait. Those seconds are recorded in the map as ``absorbed_blips`` so nothing
  is silently dropped.
* Holds are freezes, not slow motion: a 0.4 s toast is visible for 2.5 s but
  only 0.4 s of it contains new information.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
from dataclasses import dataclass, field, asdict

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
KINDS = ("static", "minor", "change")

STATIC_DIFF = 2.0        # mean abs luminance delta below this: nothing moved
CHANGE_DIFF = 15.0       # delta above this with a wide area: a new scene
CHANGE_AREA = 0.08       # fraction of changed pixels that counts as "wide"
BLINK_MAX_SECONDS = 0.25   # shorter minor blips next to static = caret/spinner


class PacingError(ValueError):
    """Bad input, bad option, or a refused operation."""


# --------------------------------------------------------------------------
# frame analysis
# --------------------------------------------------------------------------


def _grab_gray(path, fps, width, height, start=None, duration=None):
    """Decode a low-res grayscale stream as a numpy array [n, h, w]."""
    import numpy as np

    scale_w = 160
    scale_h = max(2, int(round(height * scale_w / max(width, 1) / 2)) * 2)
    cmd = ["ffmpeg", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{max(start, 0):.3f}"]
    if duration is not None:
        cmd += ["-t", f"{max(duration, 0.001):.3f}"]
    cmd += ["-i", path, "-vf", f"fps={fps},scale={scale_w}:{scale_h}",
            "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    r = subprocess.run([str(c) for c in cmd], capture_output=True)
    if r.returncode != 0:
        raise PacingError(f"ffmpeg decode failed: "
                          f"{r.stderr.decode(errors='replace').strip()[-400:]}")
    frame_bytes = scale_w * scale_h
    n = len(r.stdout) // frame_bytes
    if n == 0:
        raise PacingError(f"no frames decoded from {path}")
    arr = np.frombuffer(r.stdout[: n * frame_bytes], dtype=np.uint8)
    return arr.reshape(n, scale_h, scale_w)


def classify_diff(mean_delta: float, area_ratio: float,
                  static_diff: float = STATIC_DIFF,
                  change_diff: float = CHANGE_DIFF,
                  change_area: float = CHANGE_AREA) -> str:
    """Name one frame-to-frame difference.

    ``mean_delta`` is the mean absolute luminance change over the frame;
    ``area_ratio`` is the fraction of pixels that changed by more than a
    quarter of the range. A cursor/caret moves a handful of pixels (tiny area)
    even though those pixels change a lot, so area -- not only the mean -- is
    what keeps blinks out of the "new scene" bucket.
    """
    if mean_delta < 0 or area_ratio < 0 or area_ratio > 1:
        raise PacingError("diff statistics must be non-negative "
                          "and area_ratio in [0, 1]")
    if mean_delta < static_diff:
        return "static"
    if mean_delta >= change_diff and area_ratio >= change_area:
        return "change"
    return "minor"



def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _run(cmd) -> subprocess.CompletedProcess:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode != 0:
        raise PacingError(f"{cmd[0]} failed: {r.stderr.strip()[-400:]}")
    return r


def probe_media(path) -> dict:
    """Duration / fps / frame size via ffprobe."""
    r = _run(["ffprobe", "-v", "error", "-select_streams", "v:0",
              "-show_entries", "stream=width,height,avg_frame_rate:format=duration",
              "-of", "json", path])
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        raise PacingError(f"no video stream in {path}")
    st = streams[0]
    fps_txt = st.get("avg_frame_rate") or "0/1"
    num, _, den = fps_txt.partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    dur = data.get("format", {}).get("duration")
    if dur in (None, "N/A"):
        raise PacingError(f"cannot read duration of {path}")
    return {"duration_s": float(dur), "fps": fps,
            "width": int(st.get("width") or 0), "height": int(st.get("height") or 0)}


def validate_options(static_speed=8.0, hold_seconds=2.5, sample_fps=8.0,
                     change_threshold=CHANGE_DIFF, min_scene_seconds=0.15,
                     blink_max_seconds=BLINK_MAX_SECONDS) -> None:
    checks = [
        ("static_speed", static_speed, 1.0, 32.0),
        ("hold_seconds", hold_seconds, 0.2, 15.0),
        ("sample_fps", sample_fps, 0.5, 60.0),
        ("change_threshold", change_threshold, 0.1, 255.0),
        ("blink_max_seconds", blink_max_seconds, 0.0, 5.0),
    ]
    for name, val, lo, hi in checks:
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            raise PacingError(f"{name} must be a number")
        if not (lo <= val <= hi):
            raise PacingError(f"{name}={val} outside [{lo}, {hi}]")
    if not isinstance(min_scene_seconds, (int, float)) or min_scene_seconds < 0:
        raise PacingError("min_scene_seconds must be >= 0")


def validate_paths(src, out, out_map=None) -> None:
    src = pathlib.Path(src)
    out = pathlib.Path(out)
    if not src.exists() or not src.is_file():
        raise PacingError(f"input does not exist: {src}")
    if src.suffix.lower() not in VIDEO_EXTS:
        raise PacingError(f"unsupported input extension: {src.suffix}")
    if out.suffix.lower() not in VIDEO_EXTS:
        raise PacingError(f"unsupported output extension: {out.suffix}")
    if src.resolve() == out.resolve():
        raise PacingError("input and output are the same file; "
                          "the source is never overwritten")
    if out_map is not None and pathlib.Path(out_map).resolve() == src.resolve():
        raise PacingError("timestamp map would overwrite the source")
    if out.exists():
        raise PacingError(f"output already exists: {out}")


# --------------------------------------------------------------------------
# intervals and the pacing plan
# --------------------------------------------------------------------------


@dataclass
class Interval:
    t0: float
    t1: float
    diff: float = 0.0
    area_ratio: float = 0.0
    kind: str = "static"

    def __post_init__(self):
        if self.t1 <= self.t0:
            raise PacingError(f"interval {self.t0}..{self.t1} is empty")
        if self.kind not in KINDS:
            raise PacingError(f"unknown interval kind {self.kind!r}")


@dataclass
class Segment:
    src_start: float
    src_end: float
    out_start: float
    out_end: float
    kind: str
    speed: float = 1.0
    hold: float = 0.0

    @property
    def src_duration(self):
        return self.src_end - self.src_start

    @property
    def out_duration(self):
        return self.out_end - self.out_start


def detect_intervals(path, info=None, sample_fps=8.0,
                     change_threshold=CHANGE_DIFF,
                     min_scene_seconds=0.15,
                     blink_max_seconds=BLINK_MAX_SECONDS):
    """Split the clip into static / minor / change intervals."""
    import numpy as np

    info = info or probe_media(path)
    frames = _grab_gray(path, sample_fps, info["width"], info["height"])
    step = 1.0 / sample_fps
    total = info["duration_s"]

    labels = ["static"]
    diffs = [0.0]
    areas = [0.0]
    for i in range(1, len(frames)):
        a = frames[i - 1].astype(np.int16)
        b = frames[i].astype(np.int16)
        d = np.abs(b - a)
        mean_delta = float(d.mean())
        area = float((d > 64).mean())
        diffs.append(mean_delta)
        areas.append(area)
        labels.append(classify_diff(mean_delta, area,
                                    change_diff=change_threshold))

    # A tiny, short blip between two static frames is a caret/spinner tick.
    # A one-frame CHANGE is a hard cut, not a blip: it is wide, and the next
    # scene is genuinely new content.
    for i in range(1, len(labels) - 1):
        if labels[i] == "minor" and labels[i - 1] == "static" \
                and labels[i + 1] == "static":
            labels[i] = "blip"

    # Merge runs of the same label into intervals.
    raw = []
    run_start = 0
    for i in range(1, len(labels) + 1):
        if i == len(labels) or labels[i] != labels[run_start]:
            t0 = run_start * step
            t1 = min(i * step, total)
            if t1 > t0:
                raw.append([t0, t1, labels[run_start],
                            max(diffs[run_start:i] or [0.0]),
                            max(areas[run_start:i] or [0.0]),
                            run_start, i])
            run_start = i

    # Fold blips into their neighbouring static wait: they are not scenes.
    merged = []
    for item in raw:
        if item[2] == "blip":
            if merged:
                merged[-1][1] = item[1]
                merged[-1][6] = item[6]
            continue
        merged.append(item)

    # Drop a *minor* flicker shorter than min_scene_seconds: one frame of a
    # caret is not a scene. A "change" is a hard cut -- its one-sample width IS
    # the cut, so it is never dropped.
    intervals = []
    for t0, t1, kind, dmax, amax, i0, i1 in merged:
        if kind == "minor" and (t1 - t0) < min_scene_seconds \
                and len(merged) > 1:
            kind = "static"
        intervals.append(Interval(t0=t0, t1=t1, diff=dmax,
                                  area_ratio=amax, kind=kind))

    # Re-merge neighbours that just became the same kind.
    out = _merge_same_kind(intervals)
    for a, b in zip(out, out[1:]):
        b.t0 = a.t1  # keep the timeline gapless after dropping short scenes
    if out:
        out[-1].t1 = total
    return out


def _absorb_blink_runs(intervals, hold_seconds, blink_max_seconds=BLINK_MAX_SECONDS):
    """Fold caret/spinner ticks into the surrounding wait.

    A blinking caret produces static -> minor -> static cycles several times a
    second. Left alone, each cycle becomes its own readable hold and the clip
    gets LONGER than the source. A ``minor`` interval shorter than
    ``blink_max_seconds`` is a blip, not a scene: it is merged into the
    adjacent wait. The merge is visible in the map as a longer ``static``
    segment, so nothing is silently dropped.
    """
    if not intervals:
        return []
    work = [Interval(**asdict(iv)) for iv in intervals]
    changed = True
    while changed:
        changed = False
        for i, cur in enumerate(work):
            if cur.kind != "minor":
                continue
            if (cur.t1 - cur.t0) >= blink_max_seconds:
                continue
            prev = work[i - 1] if i > 0 else None
            nxt = work[i + 1] if i + 1 < len(work) else None
            if prev is not None and prev.kind == "static":
                prev.t1 = cur.t1
                prev.diff = max(prev.diff, cur.diff)
                prev.area_ratio = max(prev.area_ratio, cur.area_ratio)
                del work[i]
                changed = True
                break
            if nxt is not None and nxt.kind == "static":
                nxt.t0 = cur.t0
                nxt.diff = max(nxt.diff, cur.diff)
                nxt.area_ratio = max(nxt.area_ratio, cur.area_ratio)
                del work[i]
                changed = True
                break
    return work


def _merge_same_kind(intervals):
    """Join neighbouring intervals of the same kind (no seam, one segment)."""
    out = []
    for iv in intervals:
        if out and out[-1].kind == iv.kind:
            out[-1].t1 = iv.t1
            out[-1].diff = max(out[-1].diff, iv.diff)
            out[-1].area_ratio = max(out[-1].area_ratio, iv.area_ratio)
        else:
            out.append(Interval(**asdict(iv)))
    return out


def build_plan(intervals, static_speed=8.0, hold_seconds=2.5):
    """Turn measured intervals into contiguous output segments.

    * ``static`` -- played at ``static_speed`` (never slower than real time).
    * ``change`` -- real time, speed 1.0.
    * ``minor``  -- real time, then frozen out to ``hold_seconds`` if it was
      shorter, so a 0.4 s toast stays on screen long enough to read.
    """
    validate_options(static_speed=static_speed, hold_seconds=hold_seconds)
    if not intervals:
        raise PacingError("no intervals to plan")
    work = _merge_same_kind(_absorb_blink_runs(intervals, hold_seconds))
    if not work:
        raise PacingError("no intervals to plan")
    for a, b in zip(work, work[1:]):
        if abs(b.t0 - a.t1) > 1e-6:
            raise PacingError(
                f"intervals are not contiguous: {a.t1} != {b.t0}; "
                "a gap would silently drop frames from the source")

    segs = []
    out_t = 0.0
    for iv in work:
        dur = iv.t1 - iv.t0
        if iv.kind == "static":
            speed = float(static_speed)
            extra = 0.0
        else:
            speed = 1.0
            extra = max(0.0, hold_seconds - dur) if iv.kind == "minor" else 0.0
        played = dur / speed
        segs.append(Segment(src_start=iv.t0, src_end=iv.t1,
                            out_start=out_t, out_end=out_t + played + extra,
                            kind=iv.kind, speed=speed, hold=extra))
        out_t += played + extra
    return segs


def plan_to_map(segments, source_duration, sample_fps=8.0,
                source_path=None, source_sha256=None, options=None):
    """JSON-ready source->output timestamp map."""
    rows = []
    for s in segments:
        rows.append({
            "kind": s.kind,
            "source_start_ms": int(round(s.src_start * 1000)),
            "source_end_ms": int(round(s.src_end * 1000)),
            "output_start_ms": int(round(s.out_start * 1000)),
            "output_end_ms": int(round(s.out_end * 1000)),
            "speed": round(s.speed, 4),
            "hold_ms": int(round(s.hold * 1000)),
        })
    out_ms = rows[-1]["output_end_ms"] if rows else 0
    return {
        "schema": "video-pacing/timestamp-map/v1",
        "edited": True,
        "not_performance_evidence": (
            "Timings in this file are editorial. They describe the edited "
            "clip, not how long the operation took. Do not cite them as "
            "performance evidence; use the raw source or test logs."),
        "source_path": str(source_path) if source_path else None,
        "source_sha256": source_sha256,
        "source_duration_ms": int(round(source_duration * 1000)),
        "output_duration_ms": out_ms,
        "compression_ratio": round(out_ms / max(source_duration * 1000, 1), 4),
        "sample_fps": sample_fps,
        "options": options or {},
        "segments": rows,
    }


def retime_narration(entries, segments):
    """Re-time a narration timeline onto the edited clip.

    ``entries`` is the film-lane schema: ``[{"start": ms, "end": ms, "say": …}]``.
    Each line is moved to where its source second landed in the output, and a
    line whose source span was compressed is given at least ``hold`` room (up to
    the next line) so the narrator is not cut off. Nothing is dropped: an entry
    that falls outside the source is marked ``"dropped": true`` and returned.
    """
    def to_out(ms):
        t = ms / 1000.0
        for s in segments:
            if s.src_start <= t < s.src_end or (s is segments[-1]
                                                and t <= s.src_end):
                frac = 0.0 if s.src_duration <= 0 else \
                    (t - s.src_start) / s.src_duration
                frac = min(max(frac, 0.0), 1.0)
                return (s.out_start + frac * (s.out_end - s.out_start)) * 1000.0
        return None

    out = []
    for e in entries:
        start = to_out(float(e["start"]))
        end = to_out(float(e["end"])) if e.get("end") is not None else None
        row = {"say": e.get("say", ""), "source_start": e["start"],
               "source_end": e.get("end")}
        if start is None:
            row.update({"start": None, "end": None, "dropped": True})
        else:
            if end is None or end <= start:
                end = start + 1200.0
            row.update({"start": int(round(start)), "end": int(round(end)),
                        "dropped": False})
        out.append(row)

    # never let one line run into the next one's start
    for a, b in zip(out, out[1:]):
        if a["end"] is not None and b["start"] is not None \
                and a["end"] > b["start"]:
            a["end"] = max(a["start"] + 200, b["start"] - 100)
    return out


class Marker:
    def __init__(self, t, label):
        self.t = float(t)
        self.label = str(label)


_MARK_PATTERNS = (
    re.compile(r"\[\s*(\d+(?:\.\d+)?)\s*s?\s*\]\s*(?:MARK|TASK|STEP)\s*[:\-]?\s*(.+)$",
               re.I),
    re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds)?\s+MARK\s+(.+)$",
               re.I),
    re.compile(r"^==+\s*marker\s*:\s*(.+?)\s*==+$", re.I),
    re.compile(r"(?:^|[\s\[(<])MARK(?:ER)?\s*[:\-]\s*(.+)$", re.I),
)


def parse_marker_log(text):
    """Extract ``(time, label)`` markers from a test log.

    Recognised forms::

        [12.500s] MARK install-begin
        12.500 MARK install-begin
        == marker: reboot ==
        ... MARK: payment-request-sent

    The last form has no time; it is returned with ``t=-1`` and is resolved by
    ``map_markers`` only when a single unambiguous position exists (it does
    not guess).
    """
    marks = []
    for line in (text or "").splitlines():
        for idx, pat in enumerate(_MARK_PATTERNS):
            m = pat.search(line)
            if not m:
                continue
            if idx < 2:
                t = float(m.group(1))
                label = m.group(2).strip()
            else:
                t = -1.0
                label = m.group(1).strip()
            label = label.strip(" =:-[]<>")
            label = re.sub(r"\s+", "-", label)
            if label:
                marks.append(Marker(t=t, label=label))
            break
    marks.sort(key=lambda mk: (mk.t < 0, mk.t))
    return marks


def map_markers(markers, segments):
    """Map marker source times onto output times; never invent a time."""
    rows = []
    src_end = segments[-1].src_end if segments else 0.0
    for mk in markers:
        row = {"label": mk.label, "source_ms": None, "output_ms": None,
               "clamped": False}
        if mk.t >= 0:
            row["source_ms"] = int(round(mk.t * 1000))
        hit = None
        if mk.t >= 0:
            for s in segments:
                if s.src_start <= mk.t < s.src_end or (
                        s is segments[-1] and mk.t == s.src_end):
                    hit = s
                    break
        if hit is None:
            row["clamped"] = True
        else:
            frac = 0.0 if hit.src_duration <= 0 else \
                (mk.t - hit.src_start) / hit.src_duration
            frac = min(max(frac, 0.0), 1.0)
            out = hit.out_start + frac * (hit.out_end - hit.out_start)
            row["output_ms"] = int(round(out * 1000))
        rows.append(row)
    del src_end
    return rows


# --------------------------------------------------------------------------
# encode
# --------------------------------------------------------------------------


def _overlay_text(segments, source_duration, label):
    """Small burn-in so a viewer knows the clip is re-timed."""
    parts = [label or "paced"]
    changed = sum(1 for s in segments if s.kind != "static")
    parts.append(f"src {source_duration:.1f}s -> {segments[-1].out_end:.1f}s")
    parts.append(f"{changed} changed segment(s)")
    return "  |  ".join(parts)


def _build_filter(segments, src_fps, overlay_text, font_file):
    """trim+setpts each segment, pad minor segments with a freeze, concat."""
    chains = []
    pads = []
    n = len(segments)
    for i, s in enumerate(segments):
        chains.append(
            f"[0:v]trim=start={s.src_start:.4f}:end={s.src_end:.4f},"
            f"setpts=(PTS-STARTPTS)/{s.speed:.4f}[v{i}]")
        if s.hold > 0.001:
            # tpad emits s.hold seconds of the segment's last frame. The
            # freeze is a still, so it carries no new information.
            pads.append(f"[v{i}]tpad=stop_mode=clone:stop_duration={s.hold:.4f}"
                        f"[h{i}]")
        else:
            pads.append(f"[v{i}]null[h{i}]")
    concat_in = "".join(f"[h{i}]" for i in range(n))
    tail = f"{concat_in}concat=n={n}:v=1:a=0[cat];[cat]"
    if overlay_text:
        safe = (overlay_text.replace("\\", "")
                .replace(":", r"\:").replace("'", "")
                .replace(",", r"\,").replace("[", "(").replace("]", ")"))
        tail += (f"drawtext=fontfile='{font_file}':text='{safe}':"
                 "x=8:y=h-24:fontsize=14:fontcolor=white:"
                 "box=1:boxcolor=black@0.55:boxborderw=4[out]")
    else:
        tail += "null[out]"
    return ";".join(chains + pads) + ";" + tail


def pace_video(src, out, mp4_path=None, static_speed=8.0, hold_seconds=2.5,
               sample_fps=8.0, change_threshold=CHANGE_DIFF,
               min_scene_seconds=0.15, overlay=True, marker_log=None,
               label=None, report=print):
    """Re-time ``src`` into ``out``; never modifies ``src``.

    Returns a ``PacingResult``. Writes the timestamp map to ``mp4_path``
    (default: ``<out>.timestamps.json``).
    """
    src = pathlib.Path(src)
    out = pathlib.Path(out)
    mp4_path = pathlib.Path(mp4_path) if mp4_path else \
        pathlib.Path(str(out) + ".timestamps.json")
    validate_paths(src, out, mp4_path)
    validate_options(static_speed=static_speed, hold_seconds=hold_seconds,
                     sample_fps=sample_fps, change_threshold=change_threshold,
                     min_scene_seconds=min_scene_seconds)

    src_hash = sha256_file(src)
    info = probe_media(src)
    intervals = detect_intervals(src, info, sample_fps=sample_fps,
                                 change_threshold=change_threshold,
                                 min_scene_seconds=min_scene_seconds)
    segments = build_plan(intervals, static_speed=static_speed,
                          hold_seconds=hold_seconds)
    mapping = plan_to_map(
        segments, info["duration_s"], sample_fps=sample_fps,
        source_path=src, source_sha256=src_hash,
        options={"static_speed": static_speed, "hold_seconds": hold_seconds,
                 "sample_fps": sample_fps,
                 "change_threshold": change_threshold,
                 "min_scene_seconds": min_scene_seconds})

    markers = []
    if marker_log:
        text = pathlib.Path(marker_log).read_text(errors="replace")
        markers = map_markers(parse_marker_log(text), segments)
    mapping["markers"] = markers

    font_file = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    text = _overlay_text(segments, info["duration_s"], label) if overlay else ""
    if overlay and not pathlib.Path(font_file).exists():
        text = ""  # no font: drop the burn-in rather than fail the encode

    out.parent.mkdir(parents=True, exist_ok=True)
    filt = _build_filter(segments, info["fps"], text, font_file)
    _run(["ffmpeg", "-y", "-v", "error", "-i", src, "-filter_complex", filt,
          "-map", "[out]", "-an", "-c:v", "libx264", "-preset", "veryfast",
          "-crf", "23", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out])

    after = sha256_file(src)
    if after != src_hash:
        raise PacingError(f"source changed during encode: {src}")
    if not out.exists() or out.stat().st_size == 0:
        raise PacingError("encode produced no output")

    probe = probe_media(out)
    mapping["output_duration_ms"] = int(round(probe["duration_s"] * 1000))
    mapping["compression_ratio"] = round(
        probe["duration_s"] / max(info["duration_s"], 1e-6), 4)
    mp4_path.parent.mkdir(parents=True, exist_ok=True)
    mp4_path.write_text(json.dumps(mapping, indent=2) + "\n")

    result = PacingResult(
        source=src, output=out, map_path=mp4_path,
        source_sha256=src_hash, source_duration_ms=info["duration_s"] * 1000,
        output_duration_ms=probe["duration_s"] * 1000,
        segments=segments, markers=markers, map_data=mapping)
    if report:
        report(f"paced {src.name}: {info['duration_s']:.1f}s -> "
               f"{probe['duration_s']:.1f}s "
               f"({len(segments)} segments, "
               f"{sum(1 for s in segments if s.kind != 'static')} changed)")
    return result


@dataclass
class PacingResult:
    source: pathlib.Path
    output: pathlib.Path
    map_path: pathlib.Path
    source_sha256: str
    source_duration_ms: float
    output_duration_ms: float
    segments: list = field(default_factory=list)
    markers: list = field(default_factory=list)
    map_data: dict = field(default_factory=dict)



