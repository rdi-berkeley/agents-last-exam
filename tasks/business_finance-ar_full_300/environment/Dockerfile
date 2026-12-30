FROM ghcr.io/agentslastexam/container-ubuntu22-base:0.1.3

# ---- common tools: identical in every v1.1 Linux Task, so Docker builds them once ----
# One Python for the agent: python, python3 and pip are the base's /opt/python 3.12.
# /usr/local goes back to root: the base leaves it to the agent account, and root's PATH
# finds python3 there (AgentsLastExam/ale#135).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        file unzip zip p7zip-full xz-utils bzip2 jq bc ripgrep tree sqlite3 poppler-utils \
        xdotool wmctrl xxd time \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /opt/python/bin/python3 /usr/local/bin/python \
    && ln -s /opt/python/bin/pip3 /usr/local/bin/pip \
    && chown -R root:root /usr/local
# ---- end of the common tools ----

# ---- standard Python packages: identical wherever a Task brings no runtime of its own ----
RUN python -m pip install --no-cache-dir \
        numpy==2.5.4 scipy==1.18.1 pandas==3.1.1 matplotlib==3.11.2 openpyxl==3.1.5 pyyaml==6.0.3
# ---- end of the standard Python packages ----

# PDF and spreadsheet tools the v1.1 runs used: PyMuPDF 1.27.2.2 and XlsxWriter 3.2.9 were in
# v1.1's Python; pdfplumber (with pdfminer.six and pypdfium2), pypdf and lxml were installed over
# the network by many runs. Tesseract with Simplified Chinese is the OCR engine for the one
# prospectus whose fonts extract as garbled glyphs (v1.1 had none; runs downloaded one).
# pip's console scripts (pdfplumber, pymupdf, pdf2txt.py) are linked onto the agent's PATH.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-chi-sim \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir \
        pymupdf==1.27.2.2 pdfplumber==0.11.10 pdfminer.six==20260107 pypdfium2==5.15.2 \
        pypdf==6.9.2 xlsxwriter==3.2.9 lxml==6.0.2 pytesseract==0.3.13 \
    && for t in pdfplumber pymupdf pdf2txt.py dumppdf.py pypdfium2; do \
        if [ -e /opt/python/bin/$t ]; then ln -sf /opt/python/bin/$t /usr/local/bin/$t; fi; done

# The task directory: input/ holds file_list.txt (v1.1's) and the announcement archive this
# rebuild collected from East Money on 2026-11-19 (index.csv and every PDF it names), owned by
# the agent, with directories 0755 and files 0644. v1.1's software/ held Windows launchers for
# Chrome and Python and is left out. The inputs are copied from a bind mount in the same RUN that
# sets owners, modes and one modification time, the snapshot day (2026-11-19 00:00 UTC), for every
# entry of the task directory: the PDFs file_list.txt names were fetched half a day before the
# other editions, so their dates would pick them out. One RUN keeps the 5 GB archive in one layer.
ARG BASE=/media/user/data/agenthle/business_finance/ar_full_300/base
RUN --mount=type=bind,source=assets/base/input,target=/tmp/stage \
    install -d -m 0755 ${BASE} \
    && cp -r /tmp/stage ${BASE}/input \
    && install -d ${BASE}/output \
    && find ${BASE} -type d -exec chmod 0755 {} + \
    && find ${BASE} -type f -exec chmod 0644 {} + \
    && chown -R user:user ${BASE} \
    && chown user:user /media/user /media/user/data /media/user/data/agenthle \
        /media/user/data/agenthle/business_finance \
        /media/user/data/agenthle/business_finance/ar_full_300 \
    && find ${BASE} -exec touch -h -d @1795046400 {} + \
    && test "$(find ${BASE} -printf '%T@\n' | sort -u)" = 1795046400.0000000000

COPY smoke_test.py /tmp/smoke_test.py
RUN HOME=/tmp/smoke-home python /tmp/smoke_test.py ${BASE} && rm -rf /tmp/smoke_test.py /tmp/smoke-home
