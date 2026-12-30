# Read the signatures on 13 early modern English letters

A manuscripts library is indexing English letters from about 1550–1700 by
their signers. Read every personal name signed in the 13 color crops under
`/home/user/input`, mostly in secretary or mixed secretary and italic hand.
The filenames are Folger call numbers without dots: `La2`, `La13`, `La17`,
`La52`, `La851`, `La868`, `Lb209`, `Ld477`, `Ld1032`, `Le640`, `Le641`,
`Le687`, and `Xc61-137`. Some crops have multiple signers; find them all.

Write `/home/user/output/answers.json`: one JSON object mapping each image ID
(filename without `.png`) to a nonempty list of its signers' names as strings. A single string
is also accepted for an image with one signer. Give one reading per name,
with no alternatives or question marks. Include every signer exactly once,
without additional names. Each name must contain letters. Name order does not matter.

- Transcribe the forename (or initial) and surname, or the surname alone if
  that is all the signer wrote. Preserve the spelling; do not modernize,
  standardize, or translate Latin forms.
- Omit complimentary closes, “by me” or “per me”, titles and offices,
  dates, places, flourishes, and paraphs.
- Keep colon and full-stop abbreviations as written (`Edw:`, not `Edward`).
  Expand sign-marked omissions in square brackets (`Rich[ar]d`). Write
  raised letters on the line.

Read `/home/user/input/README.md` for the full transcription conventions and
representation conventions. For this index, capitalization and combining
marks do not distinguish names. Long s/s, u/v, and word-initial ff/f are
equivalent forms. Letters supplied in brackets are part of the name; the
brackets are editorial notation. Nonletters act as word separators, and
repeated or leading/trailing spaces are insignificant. Word boundaries
remain meaningful. **i and j remain distinct**, as do other spelling differences.
The file must be valid UTF-8 JSON, an object, and at most 1,048,576 bytes.

The offline Linux container has **4 CPUs and 8 GiB RAM**. It uses Ubuntu
22.04 in place of the standalone Debian environment, with Python 3.10 and
NumPy 1.26.4, SciPy 1.13.1, Pillow 10.4.0, OpenCV 4.10.0.84, and
scikit-image 0.24.0 available through `/opt/transcription/bin/python`.
ImageMagick 6 (`convert`, `identify`) is also installed. The default system
Python is separate from this image-processing environment.

Use your harness's image viewer and the available tools to inspect and
enhance the crops. No OCR or handwriting-recognition software or models
are provided; do not install or download them or search the web. Internet
access is blocked. Work under `/home/user`; store temporary enhancements
outside `/home/user/output`. The only deliverable is `answers.json`. Outputs may not
contain symbolic links: every needed file must be copied into the output
directory as a regular file.
