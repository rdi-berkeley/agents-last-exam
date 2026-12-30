"""Build-time smoke test of the Python libraries, run as the agent: imports, and MediaPipe's pose
landmarker with each of the three installed models on one frame of the reference video."""
import sys

import cv2
import imageio.v3 as iio
import imageio_ffmpeg
import matplotlib
import mediapipe as mp
import networkx
import numpy as np
import PIL
import scipy
import torch
import torchvision
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

torch.zeros(1)
capture = cv2.VideoCapture(sys.argv[1])
capture.set(cv2.CAP_PROP_POS_FRAMES, 44)
ok, frame = capture.read()
assert ok, "OpenCV cannot read the reference video"
assert iio.imread(sys.argv[1], index=44, plugin="FFMPEG").shape[:2] == frame.shape[:2]
assert imageio_ffmpeg.get_ffmpeg_exe()
image = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
for model in ("lite", "full", "heavy"):
    options = vision.PoseLandmarkerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=f"/opt/mediapipe/models/pose_landmarker_{model}.task"),
        running_mode=vision.RunningMode.IMAGE)
    with vision.PoseLandmarker.create_from_options(options) as landmarker:
        result = landmarker.detect(image)
    assert result.pose_landmarks and len(result.pose_landmarks[0]) == 33, f"{model}: no pose found"
    print(model, "landmarks", len(result.pose_landmarks[0]))
print("versions", mp.__version__, cv2.__version__, np.__version__, scipy.__version__, PIL.__version__,
      torch.__version__, torchvision.__version__, networkx.__version__, matplotlib.__version__)
