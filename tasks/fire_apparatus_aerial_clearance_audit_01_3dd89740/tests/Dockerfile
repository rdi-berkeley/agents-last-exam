FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1      && rm -rf /var/lib/apt/lists/*      && useradd --create-home --shell /bin/bash user      && pip install --no-cache-dir numpy==2.2.6 shapely==2.1.2 rasterio==1.4.3      && python3 -c "import numpy, rasterio, shapely"
LABEL ale.user="user"
CMD ["sleep", "infinity"]
