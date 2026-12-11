#!/usr/bin/env python3
"""Create a labelled, silent review derivative. Raw evidence is never modified."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile


def run(args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=600)


def duration(source):
    return float(run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                      '-of', 'csv=p=0', str(source)]).stdout.strip())


def plan(seconds, changes):
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('duration must be finite and positive')
    if any(not math.isfinite(t) or t < 0 or t > seconds for t in changes):
        raise ValueError('change times must be finite and inside the recording')
    points = sorted(set([0., seconds, *changes]))
    segments = []
    output = 0.
    for start, end in zip(points, points[1:]):
        # Show the first two seconds normally; accelerate the rest of each
        # unchanged interval. No source interval is cut from the mapping.
        split = min(end, start + 2)
        for a, b, speed in [(start, split, 1.), (split, end, 8.)]:
            if b <= a:
                continue
            hold = max(0., 2.5 - (end-start)) if b == end else 0.
            if b == seconds:
                hold = max(4., hold)
            length = (b-a)/speed + hold
            segments.append(dict(source_start=a, source_end=b, speed=speed,
                                 hold=hold, output_start=output, output_end=output+length))
            output += length
    return segments


def detect(source):
    # Conservative fallback: decode all frames, detect scene cuts. Subtle UI
    # changes and physical LEDs need explicit marker times instead.
    result = run(['ffmpeg', '-hide_banner', '-i', str(source), '-an', '-vf',
                  "select='gt(scene,0.015)',showinfo", '-f', 'null', '-'])
    return [float(t) for t in re.findall(r'pts_time:([0-9.]+)', result.stderr)]


def render(source, destination, changes=None):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists():
        raise FileExistsError('output must be a NEW directory; raw evidence is never overwritten')
    if not source.is_file():
        raise ValueError('source must be an existing video')
    seconds = duration(source)
    detection = 'scene-fallback' if changes is None else 'explicit-markers'
    changes = detect(source) if changes is None else changes
    segments = plan(seconds, changes)
    if len(segments) > 500:
        raise ValueError('more than 500 segments: use explicit semantic markers')
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Render privately; only publish a complete artifact directory on success.
    with tempfile.TemporaryDirectory(prefix='.video-review-', dir=destination.parent) as tmp:
        tmp = Path(tmp)
        for i, segment in enumerate(segments):
            a, b, speed, hold = (segment[k] for k in ('source_start', 'source_end', 'speed', 'hold'))
            label = f'RETIMED REVIEW | source {a:.2f}-{b:.2f}s | {speed:g}x | hold {hold:.1f}s'
            vf = (f'trim=start={a}:end={b},setpts=(PTS-STARTPTS)/{speed},'
                  f'tpad=stop_mode=clone:stop_duration={hold},fps=30,'
                  "scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1,"
                  f"drawtext=text='{label}':x=8:y=8:fontsize=14:fontcolor=white:box=1:boxcolor=black@0.8")
            run(['ffmpeg', '-v', 'error', '-i', str(source), '-an', '-vf', vf,
                 '-c:v', 'libx264', '-preset', 'fast', '-crf', '20', '-pix_fmt', 'yuv420p',
                 str(tmp/f'{i}.mp4')])
        (tmp/'concat.txt').write_text(''.join(f"file '{i}.mp4'\n" for i in range(len(segments))))
        run(['ffmpeg', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', str(tmp/'concat.txt'),
             '-c', 'copy', '-movflags', '+faststart', str(tmp/'review.mp4')])
        manifest = dict(retimed=True, audio='omitted; consult raw recording',
                        source_path=str(source), source_sha256=digest, source_duration=seconds,
                        output_duration=duration(tmp/'review.mp4'), segments=segments,
                        detection=detection)
        (tmp/'timeline.json').write_text(json.dumps(manifest, indent=2)+'\n')
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise RuntimeError('source changed during rendering')
        # mkdir without exist_ok prevents racing or clobbering another run.
        destination.mkdir()
        for name in ('review.mp4', 'timeline.json'):
            (tmp/name).replace(destination/name)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--out', required=True, type=Path, help='new artifact directory')
    parser.add_argument('--markers', type=Path, help='JSON array of source-relative seconds; preferred for router/LED evidence')
    args = parser.parse_args()
    changes = json.loads(args.markers.read_text()) if args.markers else None
    result = render(args.source, args.out, changes)
    print(json.dumps({'video': str(args.out/'review.mp4'), 'duration': result['output_duration']}))


if __name__ == '__main__':
    main()
