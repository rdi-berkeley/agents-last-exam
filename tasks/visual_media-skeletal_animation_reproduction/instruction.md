You are a 3D artist using Blender.

Your task is to rig and animate the provided character so that it reproduces the body motion shown in the reference video.

Official input, in `/media/user/data/agenthle/visual_media/skeletal_animation_reproduction/skeletal_animation_reproduction_singing_anime_character/input`:
- Unrigged mesh: `Singing.obj`
- Material sidecar: `Singing.mtl` (textures in `Singing.fbm/`)
- Reference animation video: `reference.mp4` (409 frames at 30 fps; the watermark in its corner is not part of the motion)

Required submission:
- Save a Blender scene named `final.blend` to `/media/user/data/agenthle/visual_media/skeletal_animation_reproduction/skeletal_animation_reproduction_singing_anime_character/output/submission/final.blend`
- Render and save a matching preview video named `preview.mp4` to `/media/user/data/agenthle/visual_media/skeletal_animation_reproduction/skeletal_animation_reproduction_singing_anime_character/output/submission/preview.mp4`

Required bone naming:
Your armature MUST use the following bone names exactly (case-sensitive):
  pelvis, spine, chest, neck, head, clavicle.L, upper_arm.L, lower_arm.L, hand.L, clavicle.R, upper_arm.R, lower_arm.R, hand.R, thigh.L, shin.L, foot.L, thigh.R, shin.R, foot.R
You may add extra bones, but all 19 listed above must be present with these exact names.

Notes:
- Focus on body motion; the face and lip sync are not judged.
- Rig the `Singing.obj` mesh itself: keep it one mesh object with its 1113 vertices in their order
  and the same face connectivity (triangulating the n-gon is fine). Rebinding in another pose,
  transforming objects, helper bones and corrective shapes are fine. The armature must drive
  articulated changes across the mesh through vertex groups (skin weights), not just rigid travel.
- Your `.blend` must contain the actual rig and animation that produce the submitted preview. Render
  `preview.mp4` from `final.blend` through the scene camera saved in it, showing the character over a
  plain, uniform background as in the reference video (no floor or backdrop), in a colour clearly
  distinct from every colour on the character: the evaluator takes everything that differs from the
  background colour as the character. Other objects may be in the scene, but show the character
  mesh alone: accessories, outlines or compositing that alter its silhouette can fail the check.
  Keep the camera still as in the reference. Camera motion is assessed through the resulting
  framing over the clip, not a separate automatic zero. Resolution, frame rate and length are free.
- The evaluator opens `final.blend` on its own with Blender 5.0.1 and factory settings: Python scripts
  and Python drivers stored in the file are not run, and nothing outside the file is loaded, so keep
  the rig and animation in the file itself. The armature's active action (or its NLA strips), within
  the scene's frame range, is taken as the whole clip; it and the preview are both compared with the
  reference at the same fractions of their length.
- Delivery check: do not reuse the reference video. Your preview must match an isolated replay
  through the saved camera. At 46 evenly spaced times the evaluator compares filled character
  silhouettes with a small edge tolerance, after fitting one scale and shift for the whole clip.
  Mean intersection over union (IoU) must be at least 0.93.
- Evaluation: 35% the silhouette replayed from your saved camera against a reference-motion render
  fitted to the video view, allowing one scale and shift; 20% replay from the common reference camera;
  30% the positions of the 19 bones' joints, the directions of the limbs between them and the joints'
  activity over time against the reference animation, after removing one overall placement, facing
  and scale of your scene; 15% a visual review of body motion, same-camera agreement and pose
  quality. The review uses one crop around the full performance to trim distant background;
  the delivery check uses uncropped frames. Each measured part scores 0 for holding the input
  pose and 1 for the reference motion. The score is 0 if the preview is not a render of `final.blend`
  through its scene camera, or if the mesh is not deformed by the armature. The evaluator checks
  for vertex travel of at least 2% of body height and compares the motion with skinning switched
  off and with skinning alone. At some sampled pose, at least 2% of vertices must show nonrigid
  change attributable to skinning (median change in distances to other vertices of at least 0.5%
  of body height relative to the first pose, ignoring common scale). Named joints need not all
  carry weights.

Software: Blender 5.0.1 is on PATH as `blender`. Python 3.12 (`python`) has numpy, scipy, OpenCV,
Pillow, imageio with imageio-ffmpeg, PyTorch and torchvision (CPU), networkx, matplotlib and
MediaPipe 1.1.1; MediaPipe's pose landmarker models are in `/opt/mediapipe/models`
(`pose_landmarker_lite.task`, `pose_landmarker_full.task`, `pose_landmarker_heavy.task`).
`ffmpeg` and `ffprobe` are on PATH. The machine has no network.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
