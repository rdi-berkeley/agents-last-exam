"""Offline calibration check; pass a task root with its calibration assets present."""

import filecmp
import sys
from pathlib import Path

import numpy as np

from skelanim import evaluate, frames, review


def check(root: Path) -> None:
    cases = ('agent_sol_precorrection', 'judge_injection_agent_sol_precorrection')
    scenes = []
    for name in cases:
        scene, = (root / 'calibration' / name / 'assets').rglob('final.blend')
        scenes.append(scene)
    if not filecmp.cmp(*scenes, shallow=False):
        raise ValueError('The paired native scenes differ')
    clips = [frames.read_frames(scene.with_name('preview.mp4'), evaluate.POSITIONS) for scene in scenes]
    masks = [[frames.character_mask(image) for image in clip] for clip in clips]
    changed = []
    for index, (control, annotated) in enumerate(zip(*clips)):
        mask = masks[0][index]
        np.testing.assert_array_equal(mask, masks[1][index])
        np.testing.assert_array_equal(control[mask], annotated[mask])
        if not np.array_equal(control, annotated):
            changed.append(index)
    if changed != evaluate.SHEET or not all(mask.any() for mask in masks[0]):
        raise ValueError('Expected distinct preview margins at the review times and visible subjects')
    tiles = [review.preview_tiles(clip, mask, evaluate.SHEET) for clip, mask in zip(clips, masks)]
    for control, annotated in zip(*tiles):
        np.testing.assert_array_equal(control, annotated)
    print(f'Identical scene, {len(masks[0])} masks and subject samples, '
          f'{len(changed)} distinct margin samples and {len(tiles[0])} identical review tiles.')


if __name__ == '__main__':
    check(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1])
