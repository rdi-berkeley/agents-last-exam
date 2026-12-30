#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends software-properties-common ca-certificates curl gnupg
add-apt-repository -y ppa:ubuntugis/ppa
add-apt-repository -y ppa:ubuntugis/ubuntugis-unstable
mkdir -p /etc/apt/keyrings
curl --fail --location --retry 3 https://download.qgis.org/downloads/qgis-archive-keyring.gpg -o /etc/apt/keyrings/qgis-archive-keyring.gpg
printf '%s\n' 'deb [signed-by=/etc/apt/keyrings/qgis-archive-keyring.gpg] https://qgis.org/ubuntugis-ltr jammy main' > /etc/apt/sources.list.d/qgis.list
apt-get update
apt-get install -y --no-install-recommends \
    qgis=1:3.44.15+36jammy-ubuntugis \
    python3-qgis=1:3.44.15+36jammy-ubuntugis \
    python3-qgis-common=1:3.44.15+36jammy-ubuntugis \
    qgis-providers=1:3.44.15+36jammy-ubuntugis \
    qgis-providers-common=1:3.44.15+36jammy-ubuntugis \
    qgis-common=1:3.44.15+36jammy-ubuntugis \
    gdal-bin python3-gdal python3-numpy python3-scipy python3-shapely python3-rasterio python3-pil
QT_QPA_PLATFORM=offscreen /usr/bin/python3 -c 'from qgis.core import Qgis; from osgeo import gdal; assert Qgis.QGIS_VERSION_INT >= 34400; assert int(gdal.VersionInfo()) >= 3080000; print(Qgis.QGIS_VERSION, gdal.VersionInfo())'
apt-get clean
rm -rf /var/lib/apt/lists/*
