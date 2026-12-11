#!/usr/bin/env python3
"""Pace a review video offline: compress waits, hold short changed states.

Examples::

    # preview the plan without encoding anything
    python3 scripts/video-pace.py clip.mp4 --out paced.mp4 --dry-run

    # encode, with markers taken from the test log
    python3 scripts/video-pace.py clip.mp4 --out paced.mp4 \
        --markers run.log --label "installer happy path"

    # reuse from another Playwright project
    python3 scripts/video-pace.py video.webm --out video-paced.mp4 \
        --static-speed 10 --hold 3

The source file is never modified. A JSON map next to the output records
source<->output timestamps; narration must use the EDITED timestamps.
"""
from __future__ import annotations

import argparse
import json
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from lib import video_pacing as vp  # noqa: E402


def build_parser():
    p = argparse.ArgumentParser(
        description="Offline video pacing for review clips "
                    "(compress static waits, hold short changed states).")
    p.add_argument("src", help="input video (mp4/mov/mkv/webm); never modified")
    p.add_argument("--out", "-o", help="output video path "
                                      "(default: <src>-paced.mp4)")
    p.add_argument("--map", dest="map_path",
                   help="timestamp map JSON (default: <out>.timestamps.json)")
    p.add_argument("--static-speed", type=float, default=8.0,
                   help="playback speed for unchanged frames (1-32, default 8)")
    p.add_argument("--hold", type=float, default=2.5,
                   help="minimum seconds a short changed state stays readable "
                        "(0.2-15, default 2.5)")
    p.add_argument("--sample-fps", type=float, default=8.0,
                   help="analysis sample rate (0.5-60, default 8)")
    p.add_argument("--change-threshold", type=float, default=vp.CHANGE_DIFF,
                   help="mean luminance delta that counts as a scene change")
    p.add_argument("--min-scene", type=float, default=0.15,
                   help="shortest change worth keeping as a scene (seconds)")
    p.add_argument("--markers", help="log file with timestamp markers")
    p.add_argument("--label", help="text burned into the overlay")
    p.add_argument("--no-overlay", action="store_true",
                   help="do not burn the edited-timing label")
    p.add_argument("--dry-run", action="store_true",
                   help="print the plan/time map as JSON, encode nothing")
    p.add_argument("--json", action="store_true",
                   help="print the result summary as JSON")
    p.add_argument("--quiet", "-q", action="store_true")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    src = pathlib.Path(args.src)
    out = pathlib.Path(args.out) if args.out else \
        src.with_name(src.stem + "-paced.mp4")
    map_path = pathlib.Path(args.map_path) if args.map_path else \
        pathlib.Path(str(out) + ".timestamps.json")

    try:
        vp.validate_paths(src, out, map_path)
        vp.validate_options(static_speed=args.static_speed,
                            hold_seconds=args.hold,
                            sample_fps=args.sample_fps,
                            change_threshold=args.change_threshold,
                            min_scene_seconds=args.min_scene)
    except vp.PacingError as exc:
        print(f"video-pace: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        try:
            info = vp.probe_media(src)
            intervals = vp.detect_intervals(
                src, info, sample_fps=args.sample_fps,
                change_threshold=args.change_threshold,
                min_scene_seconds=args.min_scene)
            segments = vp.build_plan(intervals,
                                     static_speed=args.static_speed,
                                     hold_seconds=args.hold)
        except vp.PacingError as exc:
            print(f"video-pace: {exc}", file=sys.stderr)
            return 2
        mapping = vp.plan_to_map(
            segments, info["duration_s"], sample_fps=args.sample_fps,
            source_path=src, source_sha256=vp.sha256_file(src),
            options={"static_speed": args.static_speed,
                     "hold_seconds": args.hold})
        if args.markers:
            text = pathlib.Path(args.markers).read_text(errors="replace")
            mapping["markers"] = vp.map_markers(vp.parse_marker_log(text),
                                               segments)
        print(json.dumps(mapping, indent=2))
        return 0

    try:
        result = vp.pace_video(
            src, out, mp4_path=map_path, static_speed=args.static_speed,
            hold_seconds=args.hold, sample_fps=args.sample_fps,
            change_threshold=args.change_threshold,
            min_scene_seconds=args.min_scene,
            overlay=not args.no_overlay, marker_log=args.markers,
            label=args.label,
            report=None if (args.quiet or args.json) else print)
    except vp.PacingError as exc:
        print(f"video-pace: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({
            "output": str(result.output),
            "map": str(result.map_path),
            "source_sha256": result.source_sha256,
            "source_duration_ms": round(result.source_duration_ms),
            "output_duration_ms": round(result.output_duration_ms),
            "segments": len(result.segments),
            "markers": result.markers,
        }, indent=2))
    elif not args.quiet:
        print(f"map: {result.map_path}")
        print("edited timing -- not performance evidence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
