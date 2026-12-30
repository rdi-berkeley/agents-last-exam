FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 libstdc++6      && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy==2.2.6 shapely==2.1.2 rasterio==1.4.3
RUN python3 -c 'import numpy, rasterio, shapely; print(numpy.__version__, rasterio.__version__, shapely.__version__)'
RUN useradd --create-home --shell /bin/bash user
LABEL ale.user="user"
CMD ["sleep", "infinity"]
