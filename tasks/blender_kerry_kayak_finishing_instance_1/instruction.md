# Finish the Kerry kayak sting

You are the finishing editor at a small travel-series post house. Finish the
30-second Kerry kayak travel-series sting in Blender 5.0.1.

Your task folder is `/home/user/base`. The eight originals are in `input/`:

- `clip_a.mp4`, `clip_b.mp4`, `clip_c.mp4`: three shuffled parts of one continuous
  voice-over piece. The cuts are mid-sentence; restore their spoken order.
- `plate_path.mp4`: a handheld footpath plate at 29.97 fps.
- `layout_marker_first_frame.png`: the plate at the first composite frame, with
  the guides' ground position marked.
- `lower_third_kerry.png`: the approved full-frame 1920×1080 lower-third.
- `client_brief.txt`: the producer's note.
- `brand_board.md`: the finishing specification. Its numbers and rules are the
  delivery contract, including the exact 752-frame duration at 25 fps.

Composite the opening shot into the plate, with the guides planted on the path
and following the camera's position, scale and roll. The wall, passing post and
foreground reeds must hold them out with the appropriate soft edges. Follow the
plate's exposure drift and cut in the approved lower-third on the spoken county
name. Preserve the original edit and audio as specified in the brand board.

## Deliverables

Write the following to `/home/user/base/output/`:

1. `kerry_kayak_master.mp4`: H.264 video, AAC stereo audio, 1920×1080 square pixels,
   25 fps, conforming to `brand_board.md`.
2. `final.blend`: the editable Blender project that re-renders that master
   headless from the supplied files in `input/` alone. Masks and tracks must live
   in the project.
3. `posters/composite.png`: the master frame at `00:00:03:00`, index 75 when the
   first frame is index 0.
4. `posters/lower_third.png`: the first master frame showing the lower-third.
5. `posters/end_card.png`: the last frame of the master, not a new designed card.
6. `qc_notes.txt`: three lines in this form:

   ```text
   ORDER: <first file>, <second file>, <third file>
   LOWER_THIRD_IN: HH:MM:SS:FF
   COMPOSITE_METHOD: <one sentence describing how you tracked and masked the shot>
   ```

   Use 25 fps timecode beginning at `00:00:00:00` for the first visible lower-third
   frame.

## Constraints and environment

Use the original inputs unchanged. Rotoscope the guides and paddle with Blender's
native Mask data-blocks, drawn and/or tracked in Blender; keying and matte nodes
may help with the occluders. Do not use pretrained segmentation or matting models.
The project may read only the original supplied media: no added precomposites,
external matte files, embedded generated mattes or altered packed images.

Build and render the master in Blender, not by stitching it with ffmpeg or
compositing it outside Blender. All 160 opening-composite frames matter. Do not
add extra type, music, logos or transitions. The existing burned-in guide-name
super may be retained or lost, as the brand board states.

Blender 5.0.1 is installed as `blender`, including headless CPU rendering. Python
with media/image libraries and ffmpeg are available for inspection; they do not
replace Blender for building or rendering the master. Network access is disabled.
For optional offline speech-to-text, the Python `vosk` package and English model
at `/opt/vosk/vosk-model-small-en-us-0.15` are installed.
