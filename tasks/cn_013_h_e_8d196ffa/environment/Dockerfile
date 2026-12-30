FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

RUN python3 -m pip install --no-cache-dir numpy==2.2.6 scipy==1.15.3 pandas==2.2.3 scikit-learn==1.6.1 matplotlib==3.10.3 Pillow==11.3.0      && python3 -c 'import sys, numpy, scipy, pandas, sklearn, matplotlib, PIL; assert sys.version_info >= (3, 12)'
COPY assets/public/ /home/user/task/
COPY ["assets/public/CALIBRATION.md", "/home/user/task/CALIBRATION.md"]
COPY ["assets/public/ENVIRONMENT.md", "/home/user/task/ENVIRONMENT.md"]
COPY ["assets/public/SOURCE_AND_LIMITS.md", "/home/user/task/SOURCE_AND_LIMITS.md"]
COPY ["public/tools/common.py", "/home/user/task/tools/common.py"]
COPY ["public/tools/export.py", "/home/user/task/tools/export.py"]
COPY ["public/tools/make_review_sheet.py", "/home/user/task/tools/make_review_sheet.py"]
COPY ["public/tools/validate.py", "/home/user/task/tools/validate.py"]
COPY ["public/tools/verify_inputs.py", "/home/user/task/tools/verify_inputs.py"]
RUN python3 /home/user/task/tools/verify_inputs.py      && mkdir -p /home/user/output /home/user/.config/matplotlib /home/user/.cache/matplotlib      && chown -R user:user /home/user/task /home/user/output /home/user/.config/matplotlib /home/user/.cache/matplotlib
RUN printf '%s\n' '2026-11-10-r2' > /etc/ale-task-image-revision
WORKDIR /home/user/task
