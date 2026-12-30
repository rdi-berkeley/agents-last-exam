FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# The scorer reads the workbook with openpyxl; everything else is the standard library.
RUN python3 -m pip install --no-cache-dir openpyxl==3.1.5
