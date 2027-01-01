"""Unit tests for the offline video pacing lane (lib/video_pacing.py).

The lane compresses static waits, holds short changed states long enough to
read, and emits a source/output timestamp map. These tests pin the contract:
classification, plan construction, validation, marker mapping and the real
encode path (source bytes must stay identical).
"""
import json
import pathlib
import subprocess

import pytest

pytest.importorskip("numpy")

from lib import video_pacing as vp  # noqa: E402

def test_parse_markers_and_semantic_mapping():
    text = (
        "2026-12-02 10:00:00.000 INFO boot\n"
        "[3.500s] MARK install-begin\n"
        "3.500 MARK install-begin\n"
        "== marker: reboot ==\n"
        "2026-12-02 10:00:03.250 INFO reboot fired\n"
        "[garbage] MARK\n"
    )
    marks = vp.parse_marker_log(text)
    assert marks[0].label == "install-begin"
    assert marks[0].t == pytest.approx(3.5)
    labels = [m.label for m in marks]
    assert "reboot" in labels
    assert "install-begin" in labels
    assert all(m.label for m in marks)

    intervals = [_iv(0, 3, "static"), _iv(3, 3.5, "minor"),
                 _iv(3.5, 8, "static")]
    segs = vp.build_plan(intervals, static_speed=4.0, hold_seconds=2.0)
    mapped = vp.map_markers(marks, segs)
    by_label = {m["label"]: m for m in mapped}
    assert by_label["install-begin"]["source_ms"] == 3500
    assert by_label["install-begin"]["output_ms"] is not None
    assert by_label["install-begin"]["clamped"] is False
    # a marker without a time is never given an invented one
    assert by_label["reboot"]["output_ms"] is None


def test_retime_narration_moves_lines_onto_the_edited_timeline():
    segs = vp.build_plan([_iv(0, 8, "static"), _iv(8, 8.5, "minor")],
                         static_speed=8.0, hold_seconds=2.5)
    entries = [
        {"start": 1000, "end": 2000, "say": "waiting"},
        {"start": 8000, "end": 8400, "say": "paid"},
        {"start": 60000, "end": 61000, "say": "outside"},
    ]
    out = vp.retime_narration(entries, segs)
    assert out[0]["start"] == 125          # 1 s into an 8x static block
    assert out[1]["start"] == 1000         # the minor block starts at 1 s out
    assert out[1]["end"] - out[1]["start"] >= 2000, "a hold must fit the line"
    assert out[2]["dropped"] is True
    assert out[0]["source_start"] == 1000, "the source span is preserved"


def test_map_markers_clips_marker_past_end():
    segs = vp.build_plan([_iv(0, 2, "static")], static_speed=4.0,
                         hold_seconds=2.0)
    out = vp.map_markers([vp.Marker(t=99.0, label="late")], segs)
    assert out[0]["output_ms"] is None
    assert out[0]["clamped"] is True


def test_validate_rejects_input_equals_output(tmp_path):
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    with pytest.raises(vp.PacingError):
        vp.validate_paths(src, src)


def test_validate_rejects_bad_options(tmp_path):
    src = tmp_path / "a.mp4"
    src.write_bytes(b"x")
    out = tmp_path / "b.mp4"
    bad = [
        {"static_speed": 0.9},
        {"static_speed": 50},
        {"hold_seconds": 0.1},
        {"hold_seconds": 30},
        {"sample_fps": 0},
        {"sample_fps": 100},
        {"change_threshold": 0},
        {"min_scene_seconds": -1},
    ]
    for kw in bad:
        with pytest.raises(vp.PacingError):
            vp.validate_options(**kw)
    vp.validate_paths(src, out)  # a valid pair must not raise


def test_validate_rejects_missing_input_and_bad_extension(tmp_path):
    with pytest.raises(vp.PacingError):
        vp.validate_paths(tmp_path / "nope.mp4", tmp_path / "o.mp4")
    junk = tmp_path / "in.txt"
    junk.write_bytes(b"x")
    with pytest.raises(vp.PacingError):
        vp.validate_paths(junk, tmp_path / "o.mp4")
    good = tmp_path / "in.mp4"
    good.write_bytes(b"x")
    with pytest.raises(vp.PacingError):
        vp.validate_paths(good, tmp_path / "out.txt")


# <<CHUNK3>>


def _synthetic_clip(path, seconds=6.0, fps=10):
    """Static dark, then a static scene with a big label, then static green."""
    head = max(seconds / 3.0, 0.4)
    tail = max(seconds / 3.0, 0.4)
    mid = max(seconds - head - tail, 0.3)
    hf = max(1, round(head * fps))
    mf = max(1, round(mid * fps))
    tf = max(1, round(tail * fps))
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"color=c=0x101020:s=320x180:r={fps}",
        "-f", "lavfi", "-i", f"color=c=0x20A040:s=320x180:r={fps}",
        "-f", "lavfi", "-i", f"color=c=0xF0F0F0:s=320x180:r={fps}",
        "-filter_complex",
        f"[0:v]trim=end_frame={hf},setpts=PTS-STARTPTS[v0];"
        f"[1:v]trim=end_frame={mf},setpts=PTS-STARTPTS,"
        "drawbox=x=40:y=40:w=200:h=90:color=black:t=fill,"
        "drawtext=text='install complete':fontcolor=white:fontsize=18:"
        "x=50:y=80[v1];"
        f"[2:v]trim=end_frame={tf},setpts=PTS-STARTPTS[v2];"
        "[v0][v1][v2]concat=n=3:v=1:a=0[v]",
        "-map", "[v]", "-pix_fmt", "yuv420p", str(path),
    ], check=True, capture_output=True)
    return path


def test_real_encode_preserves_source_and_emits_map(tmp_path):
    src = _synthetic_clip(tmp_path / "src.mp4", seconds=6.0)
    before = vp.sha256_file(src)
    out = tmp_path / "out.mp4"
    mp4 = tmp_path / "out.timestamps.json"

    result = vp.pace_video(
        src, out, mp4_path=mp4, static_speed=8.0, hold_seconds=2.5,
        sample_fps=10.0, min_scene_seconds=0.2, overlay=True,
    )

    assert vp.sha256_file(src) == before, "source bytes must be untouched"
    assert out.exists() and out.stat().st_size > 1000
    assert subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    mapping = json.loads(mp4.read_text())
    assert mapping["source_sha256"] == before
    assert mapping["source_path"].endswith("src.mp4")
    rows = mapping["segments"]
    assert rows[0]["source_start_ms"] == 0
    assert rows[-1]["source_end_ms"] == 6000
    assert all(r["output_end_ms"] >= r["output_start_ms"] for r in rows)
    assert result.output_duration_ms > 0
    # the static 3 s block must shrink: total shorter than the source
    assert result.output_duration_ms < 6000
    assert result.markers == [] or isinstance(result.markers, list)


def test_encode_refuses_to_overwrite_input(tmp_path):
    src = _synthetic_clip(tmp_path / "src.mp4", seconds=2.0)
    with pytest.raises(vp.PacingError):
        vp.pace_video(src, src, static_speed=4.0, hold_seconds=1.0,
                      sample_fps=5.0)


def test_probe_media_reports_fps_and_duration(tmp_path):
    src = _synthetic_clip(tmp_path / "src.mp4", seconds=2.0, fps=12)
    info = vp.probe_media(src)
    assert info["duration_s"] == pytest.approx(2.0, abs=0.15)
    assert info["fps"] == pytest.approx(12.0, abs=0.5)
    assert (info["width"], info["height"]) == (320, 180)


def test_detect_intervals_finds_the_change(tmp_path):
    src = _synthetic_clip(tmp_path / "src.mp4", seconds=4.0, fps=10)
    info = vp.probe_media(src)
    intervals = vp.detect_intervals(src, info, sample_fps=10.0)
    assert intervals[0].kind == "static"
    assert any(i.kind == "change" or i.kind == "minor" for i in intervals)
    assert intervals[-1].t1 == pytest.approx(info["duration_s"], abs=0.3)


def test_cli_dry_run_and_end_to_end(tmp_path):
    src = _synthetic_clip(tmp_path / "src.mp4", seconds=4.0)
    out = tmp_path / "o.mp4"
    r = subprocess.run([
        "python3", "scripts/video-pace.py", str(src), "--out", str(out),
        "--dry-run",
    ], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["edited"] is True
    assert not out.exists(), "dry run must not write video"

    r = subprocess.run([
        "python3", "scripts/video-pace.py", str(src), "--out", str(out),
        "--static-speed", "6", "--hold", "2", "--sample-fps", "10",
        "--quiet",
    ], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert out.exists()
    assert pathlib.Path(str(out) + ".timestamps.json").exists()

    r = subprocess.run([
        "python3", "scripts/video-pace.py", str(src), "--out", str(src),
    ], capture_output=True, text=True)
    assert r.returncode == 2, "input==output must be rejected"
    assert "same" in (r.stderr + r.stdout).lower()




def test_classify_static_minor_change():
    assert vp.classify_diff(0.2, 0.0) == "static"
    # high diff confined to a tiny region: cursor blink / caret / spinner
    assert vp.classify_diff(40.0, 0.002) == "minor"
    # small text change: also small area, but diff is low enough to be text
    assert vp.classify_diff(6.0, 0.01) == "minor"
    # anything covering a real part of the frame is a scene change
    assert vp.classify_diff(40.0, 0.2) == "change"


def test_classify_rejects_nonsense():
    with pytest.raises(vp.PacingError):
        vp.classify_diff(-1.0, 0.0)
    with pytest.raises(vp.PacingError):
        vp.classify_diff(1.0, 1.5)


def _iv(t0, t1, kind, diff=0.0, area=0.0):
    return vp.Interval(t0=t0, t1=t1, diff=diff, area_ratio=area, kind=kind)


def test_build_plan_compresses_static_and_keeps_change():
    intervals = [_iv(0, 1, "static"), _iv(1, 2, "static"), _iv(2, 2.5, "change")]
    segs = vp.build_plan(intervals, static_speed=4.0, hold_seconds=2.5)
    assert [s.kind for s in segs] == ["static", "change"]
    static, change = segs
    assert static.src_end - static.src_start == pytest.approx(2.0)
    assert static.speed == pytest.approx(4.0)
    assert static.out_end - static.out_start == pytest.approx(0.5)
    assert change.speed == pytest.approx(1.0)
    assert change.out_end - change.out_start == pytest.approx(0.5)


def test_build_plan_holds_short_changed_state_to_readable_length():
    intervals = [_iv(0, 3, "static"), _iv(3, 3.4, "minor")]
    segs = vp.build_plan(intervals, static_speed=6.0, hold_seconds=2.5)
    minor = segs[-1]
    assert minor.kind == "minor"
    assert minor.src_end - minor.src_start == pytest.approx(0.4)
    assert minor.out_end - minor.out_start == pytest.approx(2.5)
    assert minor.hold == pytest.approx(2.1)


def test_build_plan_does_not_explode_on_blinking_cursor():
    # 12 alternating 1/8 s static <-> tiny-motion intervals: a caret blink
    intervals = []
    t = 0.0
    for i in range(12):
        kind = "minor" if i % 2 else "static"
        intervals.append(_iv(t, t + 0.125, kind))
        t += 0.125
    segs = vp.build_plan(intervals, static_speed=6.0, hold_seconds=2.5)
    total = sum(s.out_end - s.out_start for s in segs)
    assert len(segs) <= 4, [s.kind for s in segs]
    assert total < 1.0


def test_build_plan_rejects_bad_options():
    with pytest.raises(vp.PacingError):
        vp.build_plan([_iv(0, 1, "static")], static_speed=0.5)
    with pytest.raises(vp.PacingError):
        vp.build_plan([_iv(0, 1, "static")], hold_seconds=-1)


def test_plan_contiguous_and_speed_is_never_under_one():
    intervals = [_iv(0, 0.5, "static"), _iv(0.5, 1.0, "static"),
                 _iv(1.0, 1.5, "change"), _iv(1.5, 2.0, "minor")]
    segs = vp.build_plan(intervals, static_speed=3.0, hold_seconds=2.0)
    assert segs[0].out_start == 0.0
    for a, b in zip(segs, segs[1:]):
        assert a.out_end == pytest.approx(b.out_start)
        assert a.src_end == pytest.approx(b.src_start)
    assert all(s.speed >= 1.0 for s in segs)
    # the two adjacent static intervals must become ONE segment
    assert [s.kind for s in segs] == ["static", "change", "minor"]


def test_build_plan_refuses_a_gap_in_the_source_timeline():
    intervals = [_iv(0, 1, "static"), _iv(1.5, 2, "change")]
    with pytest.raises(vp.PacingError, match="not contiguous"):
        vp.build_plan(intervals)


def test_plan_to_map_is_contiguous_and_complete():
    intervals = [_iv(0, 2, "static"), _iv(2, 2.4, "minor")]
    segs = vp.build_plan(intervals, static_speed=4.0, hold_seconds=1.5)
    m = vp.plan_to_map(segs, source_duration=2.4, sample_fps=8.0)
    rows = m["segments"]
    assert rows[0]["source_start_ms"] == 0
    assert rows[-1]["source_end_ms"] == 2400
    for a, b in zip(rows, rows[1:]):
        assert a["source_end_ms"] == b["source_start_ms"]
        assert a["output_end_ms"] == b["output_start_ms"]
    assert m["output_duration_ms"] == pytest.approx(rows[-1]["output_end_ms"])
    assert m["edited"] is True
    assert "not_performance_evidence" in m
