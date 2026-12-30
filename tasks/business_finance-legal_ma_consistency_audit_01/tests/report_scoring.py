"""Scorer for the share-transfer filing consistency audit (v1.1's score_audit_report.py, rebuilt).

Kept from v1.1: the four planted inconsistencies are all required (any one missing scores 0);
from 1.0, each required finding loses 0.2 when its Chinese evidence fails and 0.1 when its
locations fail, and each unsupported further finding loses 0.2; the floor is 0. A report must
be non-empty UTF-8 Markdown of at most 200,000 bytes.

Changed:
- The report is read as passages, segmented by structure, never by vocabulary: a headed
  section (its own text up to the next heading), a numbered item at the left margin, and the
  opening text of a section before its first numbered item. Both ATX and Setext headings are
  counted. A report without Markdown headings uses lines that are entirely bold as headings.
  A section whose subsections are all field
  labels (Evidence, Analysis, ...) is also read whole. A report with more than MAX_PASSAGES
  headings and numbered items scores 0, which bounds the Judge's work. v1.1 started a finding at
  any line holding a hint word (finding, issue, error, ...), so summaries and bold labels were
  charged and unhinted fabrications were never read.
- The Judge reads bounded passages for English assertions independently of exact values or
  word count. Proof additionally requires correct attribution and verified source text.
- Evidence is checked against the filings. Each Chinese quote (a run of Chinese text, or a
  quoted figure) is attributed to a document/page citation: in a labelled evidence table, the
  corresponding source column; otherwise on its own line, the citation right
  before it (only separators between), else the one right after it, else the nearest before
  it, else the next one within FOLLOWING_CITATION_GAP characters; on a line without one, the
  citation line next to its quote block (one below that starts with a dash, a bracket or
  "Source", or one above that ends with a colon, or the only one), else the last citation above
  it in the finding. It must occur on that page of the page-labelled text: compared piece by
  piece (pieces are split at whitespace and ellipses; inside a piece, Chinese and figures may be
  separated by other table cells, as the extracted tables interleave cells), ignoring
  ordinary punctuation and full/half width, not form states; a literal backslash-n (an escaped
  string) counts as a line break. A side of a conflict has evidence when a verified quote
  carries its value on a correct page of the right document and some verified quote on such a
  page holds Chinese (a figure quoted on its own is not Chinese evidence), so the wrong value
  must be attributed to the filing that carries it.
- Locations: each side needs a correct page for the relevant party and transaction;
  the Announcement's own-funds box for Buyer 1 is on page 2 only (page 3 is Buyer 2's).
  Citation forms: p. 2, p2, pp. 2, 11, pages 2 and 11, page 2 of the Announcement, 第2页, and
  document names Announcement / Document 1 / 公告 (also inside a 《...》 title), Buyer 1 /
  Transferee 1 / 受让方1 / Hangzhou Jingqi report, Buyer 2 / Transferee 2 / 受让方2 / Xiamen
  Lianxinmei report, Seller / Transferor / 转让方 / Wumart report.
- Further findings are assessed across all sections. Repeated allegations count once.
- Page citations: single pages and ranges of up to 4 pages count in full; a longer range counts
  only its ends.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

REPORT_SIZE_LIMIT_BYTES = 200_000
MAX_PASSAGES = 60
MAX_FINDING_CHARS = 12_000
PENALTY_UNSUPPORTED = 0.2
PENALTY_EVIDENCE = 0.2
PENALTY_LOCATION = 0.1
FOLLOWING_CITATION_GAP = 16
MASK = "\x00"  # replaces citations before quotes are read; it ends a quote

DOCS = ("announcement", "buyer1_report", "buyer2_report", "seller_report")
DOC_LABELS = {
    "announcement": "Announcement (公告)",
    "buyer1_report": "Buyer 1 Report (简式权益变动报告书（受让方1）, 杭州景祺)",
    "buyer2_report": "Buyer 2 Report (简式权益变动报告书（受让方2）, 厦门联芯美)",
    "seller_report": "Seller Report (简式权益变动报告书（转让方）, 物美科技)",
}

CJK = "㐀-䶿一-鿿豈-﫿"
CJK_RE = re.compile(f"[{CJK}]")
# Characters a run of Chinese evidence may hold besides ideographs: digits, spaces and the
# punctuation of figures and tables. Latin letters, quote marks, table bars and MASK end a run.
RUN_RE = re.compile(
    f"[{CJK}0-9　-〿＀-￯ \t,.:;%()\\[\\]/+*=<>~#&·—–‐-‒\\-"
    f"…√☑☒☐□■✓✔×→←、]+"
)
QUOTED_RE = re.compile(r"`([^`\n]+)`|“([^”\n]+)”|\"([^\"\n]+)\"|「([^」\n]+)」|『([^』\n]+)』")
NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\s*%?")
MARKS = "√☑☒■✓✔□☐"
MARK_TABLE = str.maketrans("☑☒■✓✔☐", "√√√√√□")

# ---- document names and page citations -------------------------------------------------------

_REPORT = r"(?:'s|’s)?\s*(?:simplified\s+)?(?:equity[- ]change\s+|equity\s+change\s+|disclosure\s+)?(?:report|filing)"
# Strong names can only mean a filing; weak names (Buyer 1, the seller) may also mean the party.
_STRONG = {
    "announcement": [r"\bannouncement", r"\b(?:document|doc\.?)\s*(?:no\.?\s*)?#?\s*1\b", r"\bann\.?(?=\s*(?:p|pp|pg|page)\b)"],
    "buyer1_report": [rf"\b(?:buyer|transferee|purchaser|acquir[eo]r)\s*[-_#]?\s*(?:1|one)\b{_REPORT}", r"\bbuyer1_report",
                      r"\b(?:document|doc\.?)\s*(?:no\.?\s*)?#?\s*2\b", rf"\b(?:hangzhou\s+)?jingqi{_REPORT}",
                      rf"杭州景祺{_REPORT}"],
    "buyer2_report": [rf"\b(?:buyer|transferee|purchaser|acquir[eo]r)\s*[-_#]?\s*(?:2|two)\b{_REPORT}", r"\bbuyer2_report",
                      r"\b(?:document|doc\.?)\s*(?:no\.?\s*)?#?\s*3\b", rf"\b(?:xiamen\s+)?lianxinmei{_REPORT}",
                      rf"厦门联芯美{_REPORT}"],
    "seller_report": [rf"\b(?:seller|transferor|vendor){_REPORT}", r"\bseller_report", r"\b(?:document|doc\.?)\s*(?:no\.?\s*)?#?\s*4\b",
                      rf"\b(?:wumart|wumei)(?:\s+(?:technology|group))?{_REPORT}", rf"物美(?:科技|集团)?{_REPORT}"],
}
_WEAK = {
    "buyer1_report": [r"\b(?:buyer|transferee|purchaser|acquir[eo]r)\s*[-_#]?\s*(?:1|one)\b", r"\bb1\b"],
    "buyer2_report": [r"\b(?:buyer|transferee|purchaser|acquir[eo]r)\s*[-_#]?\s*(?:2|two)\b", r"\bb2\b"],
    "seller_report": [r"\b(?:seller|transferor|vendor)\b"],
}


def _named(groups: dict[str, list[str]], tag: str) -> str:
    return "|".join(f"(?P<{tag}_{doc}>{'|'.join(pats)})" for doc, pats in groups.items())


_PAGE_NUM = r"\d{1,2}(?:\s*(?:[-–—~]|to)\s*\d{1,2})?"
_PAGE_LIST = rf"{_PAGE_NUM}(?:\s*(?:,|，|、|;|and|&)\s*(?:(?:pp?\.?|pages?)\s*)?{_PAGE_NUM})*"
PAGE_RE = re.compile(
    rf"(?:(?<![A-Za-z_0-9])(?:pages?|pp?|pgs?)\.?\s*#?\s*(?P<en>{_PAGE_LIST})(?![\d.]*\s*%)"
    rf"|#page=(?P<anchor>\d{{1,2}})"
    rf"|第\s*(?P<zh>{_PAGE_LIST})\s*页)",
    re.IGNORECASE,
)
# Match filing titles as names, independently of the language of the page marker.
# Bare party labels inside a Chinese quotation are not citations.
_ZH_PREFIX = r"(?:《[^》\n]{0,40}?|(?:新华百货[：:])?银川新华百货商业集团股份有限公司)?"
_ZH_SUFFIX = r"(?:[》」』])?(?:\.pdf)?"
_ZH_PAGE = r"(?=[\s)）》」』\]】,，(（:：]*(?:第|(?:pages?|pp?|pgs?)\.?\s*#?\s*\d|#page=))"
_STRONG["announcement"] += [
    rf"{_ZH_PREFIX}关于公司股东协议转让股份的公告{_ZH_SUFFIX}",
    r"《[^》\n]{0,40}?公告》",
    rf"{_ZH_PREFIX}公告{_ZH_SUFFIX}{_ZH_PAGE}",
]
for _doc, _party in (("buyer1_report", r"受让方\s*[1一]"), ("buyer2_report", r"受让方\s*[2二]"),
                     ("seller_report", r"转让方")):
    _STRONG[_doc] += [
        rf"{_ZH_PREFIX}简式权益变动报告书\s*[（(]\s*{_party}\s*[）)]{_ZH_SUFFIX}",
        rf"{_ZH_PREFIX}{_party}\s*(?:的)?(?:简式权益变动)?报告书?{_ZH_SUFFIX}",
        rf"{_ZH_PREFIX}{_party}{_ZH_SUFFIX}{_ZH_PAGE}",
    ]
DOC_RE = re.compile(f"{_named(_STRONG, 's')}|{_named(_WEAK, 'w')}", re.IGNORECASE)
OF_DOC_RE = re.compile(r"^[\s,(（]*(?:of|in|from|on)\s+(?:the\s+)?$", re.IGNORECASE)


def _pages_of(text: str) -> set[int]:
    """Pages a matched page list names: single pages, and ranges of up to 4 pages in full
    (longer ranges count only their ends)."""
    pages: set[int] = set()
    for part in re.finditer(r"(\d{1,2})(?:\s*(?:[-–—~]|to)\s*(\d{1,2}))?", text):
        start = int(part.group(1))
        end = int(part.group(2)) if part.group(2) else start
        lo, hi = min(start, end), max(start, end)
        pages.update(range(lo, hi + 1) if hi - lo <= 3 else (lo, hi))
    return pages


@dataclass
class Mention:
    doc: str
    strong: bool
    start: int
    end: int


@dataclass
class Citation:
    doc: str
    pages: set[int]
    start: int  # the span of the document name and its page marker
    end: int
    marker: int = -1  # position of the page marker; citations sharing one are alternatives


@dataclass
class Snippet:
    text: str
    start: int  # its first ideograph or digit
    end: int
    citations: list[Citation] = field(default_factory=list)


def doc_mentions(line: str) -> list[Mention]:
    found = []
    for m in DOC_RE.finditer(line):
        tag, doc = m.lastgroup.split("_", 1)
        found.append(Mention(doc, tag == "s", m.start(), m.end()))
    return found


def parse_citations(line: str, context: Mention | None) -> tuple[list[Citation], list[tuple[int, int]]]:
    """Document/page citations on one line, and the spans to mask before quotes are read
    (Chinese citations, page markers and document names).

    A page marker belongs to the document named right after it ("page 2 of the Announcement"),
    else to the nearest document named before it on the line (and, when that name could also
    mean the party, such as "Buyer 1", to the nearest filing name before it too), else to the
    nearest after it, else to the document the finding last named."""
    citations: list[Citation] = []
    mentions = doc_mentions(line)
    spans = [(x.start, x.end) for x in mentions]
    attached: set[int] = set()
    for m in PAGE_RE.finditer(line):
        pages = _pages_of(m.group("en") or m.group("anchor") or m.group("zh"))
        spans.append((m.start(), m.end()))
        after = [i for i, x in enumerate(mentions) if x.start >= m.end()]
        before = [i for i, x in enumerate(mentions) if x.end <= m.start()]
        targets: list[int] = []
        if after and OF_DOC_RE.match(line[m.end():mentions[after[0]].start]):
            targets = [after[0]]
        elif before:
            targets = [before[-1]]
            if not mentions[before[-1]].strong:
                strong = [i for i in before if mentions[i].strong]
                targets += strong[-1:]
        elif after:
            targets = [after[0]]
        for i in targets:
            x = mentions[i]
            citations.append(Citation(x.doc, pages, min(x.start, m.start()), max(x.end, m.end()), m.start()))
            attached.add(i)
        if not targets and context is not None:
            citations.append(Citation(context.doc, pages, m.start(), m.end(), m.start()))
    # A filing named without a page still anchors the quotes after it: they are attributed to it
    # and cannot be verified.
    citations += [Citation(x.doc, set(), x.start, x.end, x.start) for i, x in enumerate(mentions)
                  if x.strong and i not in attached]
    citations.sort(key=lambda c: c.start)
    return citations, spans


# ---- normalisation and quote verification ----------------------------------------------------

def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def normalize_boxes(text: str) -> str:
    text = re.sub(r"\[\s*[xX]\s*\](?=\s*[自涉])", "√", text)
    text = re.sub(r"\[\s*\](?=\s*[自涉])", "□", text)
    return text.translate(MARK_TABLE)


def flatten(text: str) -> str:
    """Keep form marks, Chinese, letters and digits; whitespace between two digits becomes '|' so that
    separate figures do not merge."""
    text = normalize_boxes(nfkc(text).lower())
    text = re.sub(r"(?<=\d)\s+(?=\d)", "|", text)
    return "".join(ch for ch in text if ch in "|√□" or ch.isdigit() or ("a" <= ch <= "z") or CJK_RE.match(ch))


def number_value(token: str) -> tuple[Decimal, bool] | None:
    token = nfkc(token).replace(",", "").replace(" ", "")
    percent = token.endswith("%")
    try:
        return Decimal(token.rstrip("%")), percent
    except InvalidOperation:
        return None


@dataclass
class Page:
    doc: str
    number: int
    text: str
    flat: str
    numbers: set[tuple[Decimal, bool]]

    @classmethod
    def from_text(cls, doc: str, number: int, text: str) -> Page:
        values = {number_value(token) for token in NUMBER_RE.findall(nfkc(text))}
        return cls(doc, number, text, flatten(text), values - {None})


Pages = dict[str, dict[int, Page]]


def load_pages(text_dir: Path) -> Pages:
    pages: Pages = {}
    for doc in DOCS:
        raw = (text_dir / f"{doc}.txt").read_text(encoding="utf-8")
        parts = re.split(r"^=== Page (\d+) ===\n", raw, flags=re.MULTILINE)
        pages[doc] = {}
        for i in range(1, len(parts), 2):
            number, text = int(parts[i]), parts[i + 1]
            pages[doc][number] = Page.from_text(doc, number, text)
    return pages


def _digit_bounded(hay: str, needle: str, start: int = 0) -> int:
    """Index of needle in hay from start, not inside a longer figure; -1 if absent."""
    pos = hay.find(needle, start)
    while pos >= 0:
        before_ok = not (needle[0].isdigit() and pos > 0 and hay[pos - 1].isdigit())
        end = pos + len(needle)
        after_ok = not (needle[-1].isdigit() and end < len(hay) and hay[end].isdigit())
        if before_ok and after_ok:
            return pos
        pos = hay.find(needle, pos + 1)
    return -1


def piece_on_page(piece: str, page: Page) -> bool:
    raw = nfkc(piece).strip()
    if NUMBER_RE.fullmatch(raw.strip(" .,:;()")):
        value = number_value(raw.strip(" .,:;()"))
        return value is not None and value in page.numbers
    flat = flatten(raw).replace("|", "")
    if not flat:
        return True
    if _digit_bounded(page.flat, flat) >= 0:
        return True
    # Table cells interleave in the extracted text: Chinese and figures of one piece may be
    # separated by other cells, so they are found in order, each within 40 characters.
    parts = re.findall(f"[{CJK}a-z√□]+|\\d+", flat)
    if len(parts) < 2:
        return False
    for first in _all_positions(page.flat, parts[0]):
        end = first + len(parts[0])
        for part in parts[1:]:
            pos = _digit_bounded(page.flat, part, end)
            if pos < 0 or pos - end > 40:
                break
            end = pos + len(part)
        else:
            return True
    return False


def _all_positions(hay: str, needle: str) -> list[int]:
    found, pos = [], _digit_bounded(hay, needle)
    while pos >= 0:
        found.append(pos)
        pos = _digit_bounded(hay, needle, pos + 1)
    return found


def quote_on_page(quote: str, page: Page) -> bool:
    quote = re.sub(rf"([√□])\s+(?=[{CJK}])", r"\1", normalize_boxes(quote))
    pieces = [p for p in re.split(r"\s+|…+|\.{3,}|⋯+", quote) if p]
    meaningful = [p for p in pieces if not re.fullmatch(r"[\d.,:;()]{1,3}", nfkc(p)) or "%" in p]
    return bool(meaningful) and all(piece_on_page(p, page) for p in meaningful)


def quote_verifies(quote: str, page_no: int, doc_pages: dict[int, Page]) -> bool:
    """On the cited page; a quote running over a page break may continue on the next page."""
    page = doc_pages.get(page_no)
    if page is None:
        return False
    if quote_on_page(quote, page):
        return True
    nxt, prv = doc_pages.get(page_no + 1), doc_pages.get(page_no - 1)
    for a, b in ((page, nxt), (prv, page)):
        if a and b:
            joined = a.text[-300:] + b.text[:300]
            if quote_on_page(quote, Page.from_text(page.doc, page_no, joined)):
                return True
    return False


# ---- report structure ------------------------------------------------------------------------

HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
NON_TITLE_RE = re.compile(r"^(?: {4}|\t| {0,3}(?:>|[-+*]\s|\d+[.)]\s|(?:[-_*]\s*){3,}$))")
BOLD_LINE_RE = re.compile(r"^\s*(?:\*\*|__)(.+?)(?:\*\*|__)\s*[:：]?\s*$")
FENCE_RE = re.compile(r"^\s*(?:>\s*)*(`{3,}|~{3,})")
ITEM_RE = re.compile(r"^(?:\*\*|__)?\s*(?:\d{1,2}[.)、]|(?:finding|issue|discrepancy|inconsistency|observation)\s*#?\s*\d{1,2}\b)",
                     re.IGNORECASE)
FIELD_TITLE_RE = re.compile(
    r"^(?:[\d.]+\s*)?(?:evidence|quotes?|quotations?|sources?|locations?|citations?|analysis|explanation|why|details?|"
    r"description|discussion|conflict|impact|assessment|recommendations?|remediation|correction|documents?|"
    r"references?|original text|supporting|原文|证据|说明)\b",
    re.IGNORECASE,
)


@dataclass
class Unit:
    title: str
    path: list[str]
    lines: list[str]
    first: int  # line range in the report, end exclusive
    stop: int
    # "section" (a heading and its own text), "item" (a numbered item), "lead" (a section's text
    # before its first numbered item) or "whole" (a section with its field-label subsections)
    kind: str
    level: int = 0

    @property
    def text(self) -> str:
        return "\n".join(self.lines).strip()


def _strip_md(title: str) -> str:
    return re.sub(r"[*_`#]+", "", title).strip()


def _fenced_lines(lines: list[str]) -> set[int]:
    fenced, opening = set(), ""
    for i, line in enumerate(lines):
        marker = FENCE_RE.match(line)
        if opening:
            fenced.add(i)
            if marker and marker[1].startswith(opening) and not line[marker.end():].strip():
                opening = ""
        elif marker:
            opening = marker[1]
            fenced.add(i)
    return fenced


def parse_units(report: str) -> list[Unit]:
    lines = report.splitlines()
    fenced = _fenced_lines(lines)
    heads: list[tuple[int, int, str]] = []
    for i, line in enumerate(lines):
        m = None if i in fenced else HEADING_RE.match(line)
        if m:
            heads.append((i, len(m.group(1)), _strip_md(m.group(2))))
        elif (i + 1 < len(lines) and i not in fenced and i + 1 not in fenced
              and (underline := SETEXT_RE.match(lines[i + 1]))
              and not SETEXT_RE.match(line) and not NON_TITLE_RE.match(line)
              and (title := _strip_md(line))):
            heads.append((i, 1 if underline[1][0] == "=" else 2, title))
    if not heads:
        heads = [(i, 7, _strip_md(m.group(1))) for i, line in enumerate(lines)
                 if i not in fenced and (m := BOLD_LINE_RE.match(line))]
    starts = [(-1, 0, "")] + heads
    units: list[Unit] = []
    for n, (idx, level, title) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        path = [t for _, _, t in _ancestors(starts, n)] + [title]
        first = max(idx, 0)
        items = _items(lines, idx + 1, end, fenced)
        units.append(Unit(title, path, lines[first:end], first, end, "section", level=level))
        if items:
            units.append(Unit(title, path, lines[first:items[0][1]], first, items[0][1], "lead", level=level))
        for label, i0, i1 in items:
            item_title = _strip_md(lines[i0])[:160]
            units.append(Unit(item_title, path + [label, item_title], lines[i0:i1], i0, i1, "item",
                              level=level + 1))
        # A section whose subsections are all field labels (Evidence, Analysis...) is also read whole.
        k = n + 1
        while k < len(starts) and starts[k][1] > level:
            k += 1
        subs = starts[n + 1:k]
        if idx >= 0 and subs and all(FIELD_TITLE_RE.match(t) for _, lv, t in subs if lv == min(x[1] for x in subs)):
            stop = starts[k][0] if k < len(starts) else len(lines)
            units.append(Unit(title, path, lines[idx:stop], idx, stop, "whole", level=level))
    return units


def count_passages(units: list[Unit]) -> int:
    """Headings and numbered items: what MAX_PASSAGES limits."""
    return sum(1 for u in units if (u.kind == "section" and u.first >= 0 and u.title) or u.kind == "item")


def outline(units: list[Unit]) -> str:
    rows = []
    for u in sorted((u for u in units if (u.kind == "section" and u.title) or u.kind == "item"),
                    key=lambda u: u.first):
        rows.append(f"    - {u.title[:160]}" if u.kind == "item" else f"{'#' * min(u.level, 6)} {u.title[:160]}")
    return "\n".join(rows)


def _ancestors(starts: list[tuple[int, int, str]], n: int) -> list[tuple[int, int, str]]:
    chain, level = [], starts[n][1]
    for k in range(n - 1, 0, -1):
        if starts[k][1] < level:
            chain.append(starts[k])
            level = starts[k][1]
    return list(reversed(chain))


def _items(lines: list[str], begin: int, end: int, fenced: set[int]) -> list[tuple[str, int, int]]:
    """Numbered items at the left margin of lines[begin:end], each up to the next one, with the
    label line (bold, or ending in a colon) that introduces their list."""
    found: list[tuple[str, int, int]] = []
    label = ""
    for i in range(begin, end):
        line = lines[i]
        if i not in fenced and ITEM_RE.match(line) and not line.startswith((" ", "\t")):
            if not found:
                prev = next((x.strip() for x in reversed(lines[begin:i]) if x.strip()), "")
                label = _strip_md(prev) if (BOLD_LINE_RE.match(prev) or prev.endswith((":", "\uff1a"))) else ""
            if found:
                found[-1] = (found[-1][0], found[-1][1], i)
            found.append((label, i, end))
    return found


# ---- reading one finding ---------------------------------------------------------------------

@dataclass
class Reading:
    citations: list[Citation]
    snippets: list[Snippet]


@dataclass
class _Line:
    text: str
    cites: list[Citation]
    snips: list[Snippet]
    fence: bool
    paired: list[tuple[int, int, list[Citation]]] = field(default_factory=list)

    @property
    def blank(self) -> bool:
        return not self.text.strip(" \t>")

    @property
    def citation_line(self) -> bool:
        """Cites a page and quotes nothing (a Chinese document name of up to 4 characters aside)."""
        return any(c.pages for c in self.cites) and all(len(CJK_RE.findall(s.text)) <= 4 for s in self.snips)


# Between a citation and its quote on one line, only these may stand.
_SEPARATORS = set(" \t:：`\"“”'‘’「」『』()（）[]【】<>|*_—–-~=" + MASK)
# A citation line below a quote that starts like this attributes the quote above it.
TRAILER_RE = re.compile(r"^[\s>*_]*(?:[—–―]|-{2,}|[(（\[【]|(?:source|cited?|ref(?:erence)?|from)\b)", re.IGNORECASE)
INTRODUCER_RE = re.compile(r"[:：]\s*[*_`]*\s*$")


def _adjacent(gap: str) -> bool:
    return all(ch in _SEPARATORS for ch in gap)


def _on_line(line: _Line, snip: Snippet) -> list[Citation]:
    cites = line.cites
    before = sorted((c for c in cites if c.end <= snip.start), key=lambda c: c.end)
    after = sorted((c for c in cites if c.start >= snip.end and c.start - snip.end <= FOLLOWING_CITATION_GAP),
                   key=lambda c: c.start)
    adj_before = [c for c in before if _adjacent(line.text[c.end:snip.start])]
    adj_after = [c for c in after if _adjacent(line.text[snip.end:c.start])]
    for group in ([c for c in adj_before if c.pages][-1:], [c for c in adj_after if c.pages][:1],
                  adj_before[-1:], before[-1:], after[:1]):
        if group:
            pick = group[0]
            break
    else:
        pick = min(cites, key=lambda c: min(abs(c.start - snip.end), abs(c.end - snip.start)))
    return [c for c in cites if c.marker == pick.marker]


def _neighbour(lines: list[_Line], n: int, step: int) -> _Line | None:
    """The citation line next to the quote block holding line n, above (step -1) or below (+1)."""
    k = n + step
    while 0 <= k < len(lines) and (lines[k].blank or lines[k].fence or (lines[k].snips and not lines[k].cites)):
        k += step
    if 0 <= k < len(lines) and lines[k].citation_line:
        return lines[k]
    return None


def _cells(line: str) -> list[tuple[int, int]]:
    """Half-open spans, keeping empty cells and ignoring optional outer pipes."""
    bars = [m.start() for m in re.finditer(r"(?<!\\)\|", line)]
    if not bars:
        return []
    edges = [-1, *bars, len(line)]
    cells = [(a + 1, b) for a, b in zip(edges, edges[1:])]
    if not line[bars[-1] + 1:].strip():
        cells.pop()
    if not line[:bars[0]].strip():
        cells.pop(0)
    return cells


def _column_pairs(headers: list[str]) -> dict[int, int]:
    """Pair like-labelled columns, including repeated unnumbered Quote / Source pairs."""
    quotes, sources = {}, {}
    for i, title in enumerate(headers):
        title = _strip_md(title).casefold()
        quote = re.search(r"\b(?:quotes?|quotations?|excerpts?|evidence|original text)\b|引文|原文|证据", title)
        source = re.search(r"\b(?:sources?|citations?|references?|locations?|documents?|filings?)\b|来源|出处", title)
        if bool(quote) == bool(source):
            continue
        match = quote or source
        key = re.sub(r"[^a-z0-9]", "", title[:match.start()] + title[match.end():])
        (quotes if quote else sources)[i] = key
    if not quotes or len(quotes) != len(sources):
        return {}
    if sorted(quotes.values()) != sorted(sources.values()):
        return dict(zip(quotes, sources))
    by_label = {}
    for i, key in reversed(sources.items()):
        by_label.setdefault(key, []).append(i)
    return {i: by_label[key].pop() for i, key in quotes.items()}


def _read_rows(text: str):
    pairs = {}
    previous = []

    context: Mention | None = None
    for raw in text.splitlines():
        # Quotes pasted as escaped strings keep their line breaks as a literal backslash-n.
        line = normalize_boxes(re.sub(r"\\[nrt]", "  ", raw))
        cells = _cells(line)
        current = [line[a:b].strip() for a, b in cells]
        if not cells:
            pairs = {}
        elif len(previous) == len(cells) and all(re.fullmatch(r":?-+:?", c) for c in current):
            pairs = _column_pairs(previous)
        previous = current
        paired = []
        if pairs:
            # Resolve each page within its own cell. A weak buyer name must not inherit
            # a strong filing name or page marker from an earlier column or row.
            cites, spans, columns = [], [], []
            for a, b in cells:
                refs, masks = parse_citations(line[a:b], None)
                for ref in refs:
                    ref.start += a
                    ref.end += a
                    ref.marker += a
                columns.append(refs)
                cites.extend(refs)
                spans.extend((a + start, a + end) for start, end in masks)
            for q, src in pairs.items():
                if q < len(cells):
                    paired.append((*cells[q], columns[src] if src < len(cells) else []))
        else:
            cites, spans = parse_citations(line, context)
        mentions = doc_mentions(line)
        if mentions:
            strong = [x for x in mentions if x.strong]
            context = (strong or mentions)[-1]
        yield line, cites, spans, paired


def cited_lines(text: str):
    for line, cites, spans, _ in _read_rows(text):
        yield line, cites, spans


def read_unit(text: str) -> Reading:
    lines: list[_Line] = []
    in_code = _fenced_lines(text.splitlines())
    for n, (line, cites, spans, paired) in enumerate(_read_rows(text)):
        masked = list(line)
        for s, e in spans:
            masked[s:e] = MASK * (e - s)
        fence = bool(FENCE_RE.match(line))  # a code block's marker line; the lines inside are read as any other
        block = n in in_code or line.lstrip().startswith(">")
        lines.append(_Line(line, cites, [] if fence else _snippets("".join(masked), block), fence, paired))
    # A finding cites after its quotes when its first quote has a citation line below it and none above.
    trailing = False
    for n, ln in enumerate(lines):
        if ln.snips and not ln.cites:
            down = _neighbour(lines, n, 1)
            trailing = _neighbour(lines, n, -1) is None and down is not None and not INTRODUCER_RE.search(down.text)
            break
    snippets: list[Snippet] = []
    seen: list[Citation] = []
    for n, ln in enumerate(lines):
        for snip in ln.snips:
            column = next((refs for a, b, refs in ln.paired if a <= snip.start < b), None)
            if column is not None:
                chosen = column  # An empty source cell must not borrow its neighbour.
            elif ln.cites:
                chosen = _on_line(ln, snip)
            else:
                up, down = _neighbour(lines, n, -1), _neighbour(lines, n, 1)
                down_ok = down is not None and not INTRODUCER_RE.search(down.text)
                if down_ok and TRAILER_RE.match(down.text):
                    chosen = [c for c in down.cites if c.pages]
                elif up is not None and INTRODUCER_RE.search(up.text):
                    chosen = [c for c in up.cites if c.pages]
                elif down_ok and (trailing or up is None or TRAILER_RE.match(up.text)):
                    chosen = [c for c in down.cites if c.pages]
                elif up is not None:
                    chosen = [c for c in up.cites if c.pages]
                elif seen:
                    chosen = [seen[-1]]
                else:
                    chosen = [c for c in lines[n + 1].cites if c.pages][:1] if n + 1 < len(lines) else []
            snip.citations = chosen
            snippets.append(snip)
        seen.extend(c for c in ln.cites if c.pages)
    return Reading([c for ln in lines for c in ln.cites if c.pages], snippets)


def _snippets(line: str, block: bool = False) -> list[Snippet]:
    """Quotes on one line: runs of Chinese, figures in quotation marks or backticks, and a figure
    on its own line of a code block or block quote (a table cell of a multi-line quote)."""
    found: list[Snippet] = []
    taken: list[tuple[int, int]] = []
    if block:
        m = re.fullmatch(r"[\s>]*(\d[\d,]*(?:\.\d+)?\s*%?)[\s。；;，,]*", line)
        if m:
            return [Snippet(m.group(1), m.start(1), m.end(1))]
    for m in QUOTED_RE.finditer(line):
        body = next(g for g in m.groups() if g is not None)
        s = m.start() + 1
        if not CJK_RE.search(body) and not re.search(r"[A-Za-z]", body) and re.search(r"\d", body) and MASK not in body:
            lead = len(body) - len(body.lstrip())
            found.append(Snippet(body.strip(), s + lead, s + len(body.rstrip())))
            taken.append((m.start(), m.end()))
    for m in RUN_RE.finditer(line):
        run = m.group(0)
        if not CJK_RE.search(run) or any(s <= m.start() < e for s, e in taken):
            continue
        first = next(i for i, ch in enumerate(run) if ch in MARKS or ch.isdigit() or CJK_RE.match(ch))
        found.append(Snippet(run[first:].rstrip(), m.start() + first, m.start() + len(run.rstrip())))
    found.sort(key=lambda s: s.start)
    return found


# ---- the four required findings --------------------------------------------------------------

AMOUNT_LOW = re.compile(r"(?<!\d)146,?660,?323(?!\d)")
AMOUNT_HIGH = re.compile(r"(?<!\d)146,?660,?332(?!\d)|壹亿肆仟陆佰陆拾陆万零叁佰叁拾贰")
PCT45 = re.compile(r"(?<![\d.])45\s*%")
PCT40 = re.compile(r"(?<![\d.])40\s*%")
OWN_FUNDS = re.compile(r"自有资金|涉及金融机构或其他主体借款")
REVERSED_FUNDS = re.compile(r"□自有资金|√(?:涉及金融机构或其他主体借款|自筹资金)")


@dataclass(frozen=True)
class Side:
    name: str
    key: re.Pattern[str]
    pages: dict[str, tuple[int, ...]]


TARGETS: dict[str, dict[str, Any]] = {
    "target_a": {
        "title": "空股股东 for 控股股东 in the Announcement (p.1)",
        "claim": "The term 空股股东 used in the filings is an error, a misprint or a wrong term (for 控股股东, "
                 "controlling shareholder).",
        "sides": [Side("typo", re.compile("空股股东"), {"announcement": (1,)})],
    },
    "target_b": {
        "title": "Buyer 2 consideration 146,660,323.00 (Announcement p.2) vs 146,660,332.00",
        "claim": "The consideration for Buyer 2 (厦门联芯美, Xiamen Lianxinmei) is stated as RMB 146,660,323.00 in one "
                 "place and RMB 146,660,332.00 in another.",
        "sides": [
            Side("wrong amount", AMOUNT_LOW, {"announcement": (2,)}),
            Side("correct amount", AMOUNT_HIGH, {"announcement": (11,), "buyer2_report": (7, 8),
                                                 "seller_report": (11, 16)}),
        ],
    },
    "target_c": {
        "title": "聚源盛业 stake in Buyer 1: 45% (Announcement p.4) vs 40% (Buyer 1 Report p.5)",
        "claim": "The partnership interest of 聚源盛业 (Juyuan Shengye) in Buyer 1 (杭州景祺, Hangzhou Jingqi) is stated "
                 "as 45% in one filing and 40% in another.",
        "sides": [
            Side("45% in the Announcement", PCT45, {"announcement": (4,)}),
            Side("40% in the Buyer 1 Report", PCT40, {"buyer1_report": (5,)}),
        ],
    },
    "target_d": {
        "title": "Buyer 1 funding: own funds (Announcement p.2) vs bank loan (Buyer 1 Report p.12)",
        "claim": "Buyer 1's (杭州景祺's) source of funds is stated as its own funds (自有资金) in one filing, but as "
                 "coming partly from a bank loan in another.",
        "sides": [
            Side("own funds or borrowing option in the Announcement", OWN_FUNDS, {"announcement": (2,)}),
            Side("bank loan in the Buyer 1 Report", re.compile("借款"), {"buyer1_report": (12,)}),
        ],
    },
}


def side_pages(side: Side) -> set[tuple[str, int]]:
    return {(doc, number) for doc, numbers in side.pages.items() for number in numbers}


def proof_region(page: Page, side: Side) -> Page:
    """Separate the two buyers where the same physical page discusses both."""
    if (page.doc, page.number) == ("announcement", 2):
        start = page.text.index("受让方2 名称")
        text = page.text[start:] if side.key == AMOUNT_LOW else page.text[:start]
    elif (page.doc, page.number) == ("seller_report", 11):
        start = page.text.index("信息披露义务人物美集团与厦门联芯美")
        text = page.text[start:page.text.index("本次股份转让前", start)]
    else:
        return page
    return Page.from_text(page.doc, page.number, text)


def carries_value(side: Side, text: str) -> bool:
    return bool(side.key.search(re.sub(r"\s+", "", nfkc(text))))


def verified_proof(side: Side, snippets: list[Snippet], page: Page, pages: Pages) -> bool:
    region = proof_region(page, side)
    verified = []
    for snippet in snippets:
        if not any(ref.doc == page.doc and page.number in ref.pages for ref in snippet.citations):
            continue
        if side.key == OWN_FUNDS and REVERSED_FUNDS.search(flatten(snippet.text)):
            return False
        if region is page:
            valid = quote_verifies(snippet.text, page.number, pages[page.doc])
        else:
            valid = quote_on_page(snippet.text, region)
        if valid:
            verified.append(snippet.text)
    return (any(carries_value(side, text) for text in verified)
            and any(CJK_RE.search(text) for text in verified))


def check_target(target: dict[str, Any], reading: Reading, pages: Pages) -> dict[str, Any]:
    sides = []
    for side in target["sides"]:
        allowed = side_pages(side)
        cited = sorted(allowed.intersection((ref.doc, number) for ref in reading.citations for number in ref.pages))
        verified = [f"{doc}:{number}" for doc, number in cited
                    if verified_proof(side, reading.snippets, pages[doc][number], pages)]
        sides.append({"side": side.name, "location_ok": bool(cited), "evidence_ok": bool(verified),
                      "verified_pages": verified})
    return {
        "evidence_ok": all(s["evidence_ok"] for s in sides),
        "location_ok": all(s["location_ok"] for s in sides),
        "sides": sides,
    }


# ---- scoring ---------------------------------------------------------------------------------

Confirm = Callable[[list[dict[str, Any]]], list[dict[str, dict[str, Any]]]]
Assess = Callable[[list[dict[str, Any]], str], list[dict[str, Any]]]


def chunks(text: str):
    while len(text) > MAX_FINDING_CHARS:
        boundary = text.rfind("\n", MAX_FINDING_CHARS // 2, MAX_FINDING_CHARS) + 1
        end = boundary or MAX_FINDING_CHARS
        yield text[:end]
        text = text[end:]
    if text:
        yield text


def review_sections(units: list[Unit], pages: Pages) -> list[dict[str, Any]]:
    """Cover the report once, including all table rows and numbered items."""
    sections = []
    for unit in units:
        if unit.kind != "section" or not unit.text:
            continue
        cited = sorted({(ref.doc, number) for _, refs, _ in cited_lines(unit.text) for ref in refs
                        for number in ref.pages if number in pages[ref.doc]})
        previous = ""
        for part in chunks(unit.text):
            sections.append({"title": unit.title[:160] or "(opening)",
                             "path": [title[:160] for title in unit.path if title],
                             "text": part, "context": previous, "pages": cited})
            previous = part[-600:]
    return sections


def score_report(report: str, pages: Pages, confirm: Confirm, assess: Assess) -> dict[str, Any]:
    if not report.strip():
        return {"score": 0.0, "reason": "empty report"}
    if len(report.encode("utf-8")) > REPORT_SIZE_LIMIT_BYTES:
        return {"score": 0.0, "reason": "report larger than 200,000 bytes"}
    units = parse_units(report)
    passages = count_passages(units)
    if passages > MAX_PASSAGES:
        return {"score": 0.0, "reason": f"{passages} headings and numbered items, more than {MAX_PASSAGES}"}

    candidates = [unit for unit in units if len(unit.text) <= MAX_FINDING_CHARS
                  and re.search(r"[a-zA-Z]", unit.text)]
    replies = confirm([{"text": unit.text, "path": [title[:160] for title in unit.path if title]}
                       for unit in candidates]) if candidates else []
    per_target = {key: {"finding": None} for key in TARGETS}
    ranks = {}
    for unit, claims in zip(candidates, replies, strict=True):
        if not claims:
            continue
        reading = read_unit(unit.text)
        for key, verdict in claims.items():
            result = check_target(TARGETS[key], reading, pages)
            result["location_ok"] &= verdict["locations_linked"]
            result["evidence_ok"] &= verdict["attributed"] and result["location_ok"]
            rank = (result["evidence_ok"], result["location_ok"],
                    sum(side["evidence_ok"] + side["location_ok"] for side in result["sides"]),
                    -len(unit.text))
            if key not in ranks or rank > ranks[key]:
                ranks[key] = rank
                per_target[key] = {"finding": unit.title[:160] or "(opening)", **result,
                                   "locations_linked": verdict["locations_linked"],
                                   "attribution_ok": verdict["attributed"], "reason": verdict["reason"]}

    missing = [key for key in TARGETS if key not in ranks]
    evidence_failed = [key for key in TARGETS if key in ranks and not per_target[key]["evidence_ok"]]
    location_failed = [key for key in TARGETS if key in ranks and not per_target[key]["location_ok"]]
    diagnostics = {"required_stated": len(ranks), "required_total": len(TARGETS),
                   "required_evidenced": len(ranks) - len(evidence_failed),
                   "required_located": len(ranks) - len(location_failed), "targets": per_target,
                   "evidence_failed": evidence_failed, "location_failed": location_failed}
    if missing:
        return {"score": 0.0, "reason": "required findings not stated", "missing_targets": missing,
                **diagnostics}

    findings = assess(review_sections(units, pages), outline(units))
    unsupported = [claim["claim"] for claim in findings if not claim["supported"]]
    score = (1.0 - PENALTY_UNSUPPORTED * len(unsupported) - PENALTY_EVIDENCE * len(evidence_failed)
             - PENALTY_LOCATION * len(location_failed))
    return {"score": max(0.0, round(score, 6)), "reason": "scored", **diagnostics,
            "unsupported_findings": unsupported, "further_findings": findings,
            "supported_extras": len(findings) - len(unsupported),
            "quoted_supported_extras": sum(claim["supported"] and claim["quoted"] for claim in findings)}
