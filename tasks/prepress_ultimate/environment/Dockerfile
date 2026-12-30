FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
COPY --from=ghcr.io/astral-sh/uv:0.8.22 /uv /usr/local/bin/uv
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      gimp xvfb xauth xdotool fontconfig squashfs-tools libcups2 libpaper1 libxt6      libx11-6 libglu1-mesa libxcb-xinerama0 libxcb-cursor0 ca-certificates      && rm -rf /var/lib/apt/lists/*
COPY assets/scribus-1.6.4.AppImage assets/gs_10.02.1_amd64_snap.tgz /opt/install/
COPY install.sh scribus /opt/install/
RUN bash /opt/install/install.sh && rm -rf /opt/install
RUN UV_PYTHON_INSTALL_DIR=/opt/python uv python install 3.12.11      && ln -sf /opt/python/cpython-3.12.11-linux-x86_64-gnu/bin/python3.12 /usr/local/bin/python3      && uv pip install --python /usr/local/bin/python3 --break-system-packages         numpy==2.4.6 scipy==1.17.1 Pillow==12.3.0 PyMuPDF==1.28.2         fonttools==4.65.0 opencv-python-headless==4.13.0.92 scikit-image==0.26.0         tifffile==2026.3.3 imagecodecs==2026.3.6 pypdf==6.9.1      && uv cache clean
COPY assets/workspace/ /home/user/workspace/
RUN install -d -o user -g user /home/user/workspace/output      && install -d /usr/local/share/fonts/prepress /usr/share/color/icc/prepress      && cp /home/user/workspace/input/NotoSans-*.ttf /usr/local/share/fonts/prepress/      && cp /home/user/workspace/input/profiles/*.ic* /usr/share/color/icc/prepress/      && fc-cache -f      && chown -R user:user /home/user/workspace      && useradd --system --create-home --home-dir /opt/prepress-native --shell /bin/sh prepress-native
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
ENV PREPRESS_SCRIBUS_RUNTIME=/opt/scribus
WORKDIR /home/user/workspace
