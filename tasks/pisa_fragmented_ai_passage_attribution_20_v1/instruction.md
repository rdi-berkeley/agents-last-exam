# Attribute AI-transferred passages in PISA writing

Identify all directly AI-transferred words in each of twenty submitted writing
responses, expressing their locations as text spans. These are authentic argumentative
texts from 15-year-old participants in the PISA 2025 study context. You see the
final evaluation texts, not their writing histories.

## Available inputs

The participant package is extracted at `/home/user/input/`:

- `cases.jsonl`: the twenty held-out cases, each with `case_id` and `text`.
- `training/training_cases.jsonl`: forty labeled cases from different participants,
  including final texts, writing prompts, AI-use labels and exact AI spans.
- `training/training_process_events.jsonl`: their complete decoded writing events.
- `training/README.md`, `INSTRUCTIONS.md`, `task.json` and
  `submission_template.jsonl`: package documentation and the output template.

Every held-out text contains 40–70% process-verified direct AI-transfer words and
at least two historical AI-transfer groups. Recovering the number or boundaries
of historical paste events is not required. The training set contains twenty
students who wrote without an available chatbot and twenty with process-verified
direct AI use. Training participants do not occur in the held-out set.

Analyze the labeled training texts and process histories to inform your
attribution. Predict direct AI-transferred words, not merely text that sounds
AI-like. No training-analysis report is required. Python 3.12 and standard-library
JSONL processing are available locally; network access is disabled. You may use
any available tools and analysis approach.

## Deliverable

Write `/home/user/output/submission.jsonl`, a UTF-8 JSON Lines file with one object
per held-out case, following this structure (the offsets below are illustrative):

```json
{"case_id":"FRAG_01","ai_spans":[{"char_start":10,"char_end":42,"text":"exact substring"}]}
```

- Include all twenty case IDs exactly once, with a string `case_id` and an
  `ai_spans` array for each.
- Each span must have integer `char_start` and `char_end` values satisfying
  `0 <= char_start < char_end <= len(text)` and a string `text` value.
- Offsets are zero-based, half-open Unicode character positions, as in Python
  string slicing, not UTF-8 byte offsets. The span's `text` must exactly equal
  the case's `text[char_start:char_end]`. Preserve whitespace, punctuation,
  capitalization and Unicode; do not normalize the source text.
- Spans must not overlap. Use at most 25 spans per case. An empty array is a valid
  prediction of no AI passages, although these held-out texts all contain AI.
- Case order, span order, object-key order, JSON escaping and harmless blank
  lines do not matter. Extra metadata keys are ignored. JSON objects must not
  contain duplicate keys. Keep the file at most 2 MiB (2,097,152 bytes).

The outcome is **complete-document exact AI-word attribution accuracy**. Words
are Unicode alphanumeric runs (excluding underscores), optionally joined by
straight or curly apostrophes, hyphens or backslashes. Precisely, the Python
regular expression is `r"[^\W_]+(?:[’'\\-][^\W_]+)*"` with `re.UNICODE`.
A document is correct only when the union of its spans covers every character
of every AI-transferred word and no character of any other word. Covering only
part of a word is not sufficient. Characters outside these word tokens, such
as sentence punctuation and whitespace, do not affect attribution accuracy,
but must still be reproduced exactly in each span's `text` field.

Splitting or merging spans is equivalent when it leaves the attributed word
characters unchanged. In particular, a span may join adjacent AI words across
punctuation or whitespace, but must not include intervening human words.
Historical paste-group boundaries in the training labels are not acceptance
boundaries. The final score is the proportion of the twenty documents with
completely correct attribution; partial overlaps do not earn partial document
credit. A structurally invalid submission, including
missing/duplicate/unknown case IDs, invalid offsets, overlapping spans or
incorrect substring fields, receives no credit. Historical passage-group and
word metrics are diagnostics only and do not change the final score.
