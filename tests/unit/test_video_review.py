"""Offline renderer contracts; no router or network access."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('video_review', ROOT / 'scripts/video-review.py')
vp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vp)


class ReviewTests(unittest.TestCase):
    def test_plan_covers_source_and_holds_brief_states(self):
        plan = vp.plan(20, [0, 10, 10.2, 20])
        self.assertEqual(plan[0]['source_start'], 0)
        self.assertEqual(plan[-1]['source_end'], 20)
        for left, right in zip(plan, plan[1:]):
            self.assertEqual(left['source_end'], right['source_start'])
        self.assertTrue(any(p['speed'] > 1 for p in plan))
        self.assertTrue(any(p['hold'] >= 2 for p in plan))
        self.assertGreaterEqual(plan[-1]['hold'], 4)

    def test_invalid_times(self):
        for duration, changes in [(0, []), (float('nan'), []), (3, [-1]), (3, [4]), (3, [float('inf')])]:
            with self.assertRaises(ValueError):
                vp.plan(duration, changes)

    def test_real_render_and_input_immutability(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d)/'raw.mp4', Path(d)/'review'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=blue:s=160x120:r=10:d=6', '-c:v', 'libx264', str(src)], check=True)
            before = hashlib.sha256(src.read_bytes()).hexdigest()
            vp.render(src, dst, [0, 3, 3.2, 6])
            data = json.loads((dst/'timeline.json').read_text())
            self.assertEqual(before, data['source_sha256'])
            self.assertEqual(before, hashlib.sha256(src.read_bytes()).hexdigest())
            actual = vp.duration(dst/'review.mp4')
            self.assertAlmostEqual(actual, data['output_duration'], delta=.4)
            self.assertTrue(data['retimed'])
            self.assertTrue((dst/'review.mp4').stat().st_size > 1000)
            with self.assertRaises(FileExistsError):
                vp.render(src, dst, [])

    def test_output_must_be_new_directory(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'raw.mp4'
            p.write_bytes(b'original')
            with self.assertRaises(FileExistsError):
                vp.render(p, p, [])
            self.assertEqual(p.read_bytes(), b'original')


if __name__ == '__main__':
    unittest.main()
