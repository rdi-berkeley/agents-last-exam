FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest

USER root
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends      libopenslide0 libopenslide-dev openslide-tools      && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir      openslide-python==1.4.2 Pillow==11.1.0 numpy==2.2.3 matplotlib==3.10.1      && python3 -c "import openslide, PIL, numpy, matplotlib; print(openslide.__version__)"
COPY assets/slide.tif /home/user/input/slide.tif
COPY assets/slide_metadata.json /home/user/input/slide_metadata.json
RUN chmod 755 /home/user/input && chmod 444 /home/user/input/slide.tif /home/user/input/slide_metadata.json      && install -d -o user -g user /home/user/output      && python3 -c "import openslide; slide = openslide.OpenSlide('/home/user/input/slide.tif'); assert slide.dimensions == (96651, 197226); assert slide.level_count == 9; assert slide.get_thumbnail((256, 256)).width > 0; slide.close()"
WORKDIR /home/user
