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

# Chinese fonts, so that rendered pages show every character: Buyer 1 p.12 sets one character
# in a SimSun font the PDF does not embed, and without a CJK font pdftoppm draws it as a box.
# v1.1's machine had both. ImageMagick, which v1.1 had and its runs used to crop rendered pages
# (poppler-utils, which reads and renders the PDFs, is in the common tools).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        fonts-noto-cjk=1:20220127+repack1-1 fonts-wqy-zenhei=0.9.45-8 \
        imagemagick=8:6.9.11.60+dfsg-1.3ubuntu0.22.04.5 \
    && rm -rf /var/lib/apt/lists/* \
    && fc-list :lang=zh family | grep -q .

# The task directory: v1.1's four PDFs, their page-labelled text, the brief and the manifest
# (assets/), the corrected brief, manifest and Python helper (overrides/), an empty output
# directory. v1.1's encrypted reference archive is left out. The two PDFs v1.1 edited show the
# edit (its date, a WPS /PieceInfo, a rewritten layout, and on Buyer 1 p.12 a non-embedded font
# for the planted 借): resave_pdfs.py re-saves all four the same way with pikepdf, drawing 借 in
# the page's embedded SimSun subset with the outline of the Noto Serif CJK SC glyph that renders
# it now; it checks every file's page count and pdftotext output are unchanged. pikepdf and
# fontTools are installed for that step only.
ARG BASE=/media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01/base
COPY --chown=user:user assets/base/input/ ${BASE}/input/
COPY --chown=user:user overrides/ ${BASE}/
COPY resave_pdfs.py /tmp/resave_pdfs.py
RUN python3 -m pip install --no-cache-dir --target /tmp/resave pikepdf==10.17.0 fonttools==4.68.0 \
    && PYTHONPATH=/tmp/resave python3 /tmp/resave_pdfs.py ${BASE}/input/source_documents \
    && rm -rf /tmp/resave /tmp/resave_pdfs.py \
    && chown user:user ${BASE}/input/source_documents/*.pdf \
    && install -d -o user -g user ${BASE}/output \
    && chmod -R u+rwX,go+rX,go-w ${BASE} \
    && chmod 0755 ${BASE}/software/python \
    && chown user:user /media/user/data/agenthle /media/user/data/agenthle/business_finance \
        /media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01 ${BASE} \
    && su user -s /bin/sh -c "cd ${BASE} && software/python -c 'import sys; assert sys.flags.utf8_mode' \
        && pdftotext -f 12 -l 12 input/source_documents/buyer1_report.pdf - | grep -q 借款"
