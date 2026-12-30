#!/usr/bin/env bash
# The reference outcome: v1.1's released gold findings (gold_findings.md), the four planted
# inconsistencies with their Chinese evidence and pages. Before writing it, the solution checks,
# as the agent account and offline, that the tools an agent reads the filings with work: the
# software/python helper, poppler's text extraction of every page the gold findings cite, and a
# rendering of Buyer 1 p.12, whose 借 is set in a SimSun font the PDF does not embed, with a
# Chinese font installed, cropped with ImageMagick.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
base=/media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01/base
cd "$base"
software/python -c 'import sys; assert sys.flags.utf8_mode and sys.version_info >= (3, 12)'
page() { pdftotext -f "$2" -l "$2" "input/source_documents/$1.pdf" - | tr -d ' \n'; }
page announcement 1 | grep -q '空股股东物美科技集团有限公司'
page announcement 2 | grep -q '146,660,323.00'
page announcement 2 | grep -q '√自有资金'
page announcement 4 | grep -q '聚源盛业投资（宁波）有限公司持有45%合伙份额'
page announcement 11 | grep -q '146,660,332.00元'
page buyer1_report 5 | grep -q '聚源盛业投资（宁波）有限公司持有40%合伙份额'
page buyer1_report 12 | grep -q '本次权益变动资金来源部分来源于信息披露义务人向银行的借款'
page buyer2_report 7 | grep -q '146,660,332.00元'
fc-list :lang=zh family | grep -q 'CJK'
tmp=$(mktemp -d)
pdftoppm -f 12 -l 12 -r 110 -png input/source_documents/buyer1_report.pdf "$tmp/page"
convert "$tmp"/page-12.png -crop 900x120+0+800 "$tmp/crop.png"
identify "$tmp/crop.png" | grep -q PNG
rm -rf "$tmp"
install -D -m 0644 "$here/assets/audit_report.md" "$base/output/audit_report.md"
