"""MediaPipe's pose landmarker, offline, with the heavy model on a frame of the input video."""
import cv2
import mediapipe as mp
from mediapipe.tasks import python as tasks
from mediapipe.tasks.python import vision

video = ("/media/user/data/agenthle/visual_media/skeletal_animation_reproduction/"
         "skeletal_animation_reproduction_singing_anime_character/input/reference.mp4")
capture = cv2.VideoCapture(video)
capture.set(cv2.CAP_PROP_POS_FRAMES, 200)
ok, frame = capture.read()
assert ok, "cannot read the input video"
options = vision.PoseLandmarkerOptions(
    base_options=tasks.BaseOptions(model_asset_path="/opt/mediapipe/models/pose_landmarker_heavy.task"),
    running_mode=vision.RunningMode.IMAGE)
with vision.PoseLandmarker.create_from_options(options) as landmarker:
    result = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
assert result.pose_landmarks, "no pose found"
print("mediapipe", mp.__version__, "landmarks", len(result.pose_landmarks[0]))
