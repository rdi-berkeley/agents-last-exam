FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# The scorer reads the workbook with openpyxl, as v1.1's did.
RUN python3 -m pip install --no-cache-dir openpyxl==3.1.5 et-xmlfile==2.0.0
