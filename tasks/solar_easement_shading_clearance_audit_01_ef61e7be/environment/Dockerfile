FROM ghcr.io/agentslastexam/container-ubuntu22-base:latest
USER root
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg software-properties-common      && add-apt-repository -y ppa:ubuntugis/ubuntugis-unstable      && mkdir -p /etc/apt/keyrings      && curl -fsSL https://download.qgis.org/downloads/qgis-archive-keyring.gpg -o /etc/apt/keyrings/qgis-archive-keyring.gpg      && printf 'deb [signed-by=/etc/apt/keyrings/qgis-archive-keyring.gpg] https://qgis.org/ubuntugis-ltr jammy main\n' > /etc/apt/sources.list.d/qgis.list      && apt-get update && apt-get install -y --no-install-recommends qgis python3-qgis gdal-bin python3-gdal python3-numpy python3-scipy python3-shapely python3-rasterio python3-geopandas python3-pil sqlite3      && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL https://micro.mamba.pm/api/micromamba/linux-64/latest -o /tmp/solar-micromamba.tar.bz2      && mkdir -p /opt/micromamba      && tar -xjf /tmp/solar-micromamba.tar.bz2 -C /opt/micromamba bin/micromamba      && MAMBA_ROOT_PREFIX=/opt/solar-mamba /opt/micromamba/bin/micromamba create -y -p /opt/solar-gdal -c conda-forge python=3.12 gdal=3.10 numpy scipy shapely rasterio geopandas pillow      && MAMBA_ROOT_PREFIX=/opt/solar-mamba /opt/micromamba/bin/micromamba clean -a -y      && rm /tmp/solar-micromamba.tar.bz2
ENV PATH="/opt/solar-gdal/bin:${PATH}"
COPY solar_gdal_runtime.py /opt/solar-gdal/lib/python3.12/site-packages/solar_gdal_runtime.py
RUN printf 'import solar_gdal_runtime\n' > /opt/solar-gdal/lib/python3.12/site-packages/solar_gdal_runtime.pth
COPY assets/input/ /home/user/input/
RUN chown -R root:root /home/user/input && chmod 0555 /home/user/input && chmod 0444 /home/user/input/*      && install -d -o user -g user /home/user/output /home/user/work
COPY check.py /opt/solar-environment-check.py
COPY standalone_check.py /opt/solar-standalone-check.py
RUN runuser -u user -- env QT_QPA_PLATFORM=offscreen /usr/bin/python3 /opt/solar-environment-check.py
