FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
RUN python3 -m pip install --no-cache-dir Pillow==11.3.0 imageio-ffmpeg==0.6.0      && python3 -c "import imageio_ffmpeg, os; os.symlink(imageio_ffmpeg.get_ffmpeg_exe(), '/usr/local/bin/ffmpeg')"      && python3 -c "import sys, PIL; assert sys.version_info[:2] == (3, 12); assert PIL.__version__ == '11.3.0'"      && ffmpeg -version
COPY assets/task /home/user/task
COPY tools /opt/cua-public-tools
COPY ["assets/build-revision.txt", "/opt/cua-build-revision.txt"]
RUN for case in video_01 video_02 video_03; do        cp -a /opt/cua-public-tools /home/user/task/cases/$case/tools;        install -d -o user -g user /home/user/task/cases/$case/output /home/user/task/cases/$case/work;      done      && chmod -R a+rX /home/user/task
WORKDIR /home/user/task
