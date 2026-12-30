FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# The scorer decodes each delivered capture with Pillow (the solver's version), finds the game
# screen in it with OpenCV's template matching and compares it with the canonical first-arrival
# frames in assets/canonical. It runs no agent code and calls no Judge.
RUN python3 -m pip install --no-cache-dir pillow==13.0.0 numpy==2.5.4 opencv-python-headless==5.1.0.95 \
    && HOME=/tmp/smoke python3 -c "import cv2, numpy, PIL; print(cv2.__version__)" && rm -rf /tmp/smoke
