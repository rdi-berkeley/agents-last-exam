# Chinese cursive character transcription

Transcribe the 16 isolated Chinese characters in `/home/user/input/001.png` through `/home/user/input/016.png`. Each PNG contains one primary character written in highly cursive Chinese brush calligraphy (草书).

Visually inspect every image in filename order and identify its single character. Use the modern simplified Chinese form where a simplified form exists. If you genuinely cannot identify a character, use the string `UNKNOWN` instead of giving alternatives.

Save your final output to `/home/user/output/predictions.json` as a UTF-8 JSON object, at most 1 MiB (1,048,576 bytes). Include exactly the 16 complete image filenames as unique keys, from `001.png` through `016.png`, with no missing or additional keys. Each value must be a string containing exactly one Unicode Chinese character, or `UNKNOWN`. JSON whitespace, key order, and literal versus JSON-escaped Unicode are unrestricted; surrounding whitespace in a value is ignored.

The file must contain only this JSON object: no explanations, confidence scores, lists of alternatives, Markdown, or text outside the object.

Do not rename, edit, enhance, replace, or omit any input image. The input images must remain byte-for-byte unchanged.

This environment uses Linux rather than macOS, with Python 3.12 or later and a PNG-compatible desktop image viewer available. The image-viewing and JSON-output workflow is unchanged, and network access is disabled.
