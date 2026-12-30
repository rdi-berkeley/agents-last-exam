FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# The scorer's libraries at the solver's versions (v1.1's lock): pandas and NumPy read the CSVs,
# SciPy matches transcripts, tifffile with imagecodecs reads the mask in any TIFF compression.
RUN python3 -m pip install --no-cache-dir \
        numpy==1.26.4 pandas==2.2.3 scipy==1.12.0 tifffile==2024.4.24 imagecodecs==2026.1.14
