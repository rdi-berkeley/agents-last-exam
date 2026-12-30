# Confidential Wu recordings → Mandarin text

You are transcribing 100 confidential Wu Chinese speech clips: Shanghainese,
Suzhounese, and Wu mixed with Mandarin. Render every clip verbatim as Standard
Mandarin text in simplified Chinese characters, keeping the speaker's meaning
and wording as closely as Mandarin allows. Keep repetitions, false starts, and
names as spoken. Interjections such as 啊 and 嗯 are optional. Write numbers in
Chinese characters; punctuation is optional. Do not summarize the recordings.

## Workstation

This is an offline Ubuntu workstation with **4 CPU cores, 8 GiB memory, and no
GPU**. The recordings must remain confidential: do not attempt to access the
internet, use cloud services, or install software from outside this machine.
You may write your own scripts and use the locally supplied software and data.

- Clips to transcribe: `/home/user/input/clips/clip_001.wav` through
  `/home/user/input/clips/clip_100.wav` (16 kHz mono WAV, about 2–6 seconds each).
- Previously approved examples from different recordings:
  `/home/user/input/demos/demo_001.wav` through `demo_500.wav`, with their Mandarin
  renderings in `/home/user/input/demos/mandarin.json` (500 examples, about
  52 minutes of audio).
- Software: `/home/user/software/`, including a general-purpose Mandarin
  recognizer (sherpa-onnx Paraformer, int8) and a universal phone recognizer
  (Allosaurus uni2005). Neither was trained on Wu. Model-loading examples are in
  `/home/user/software/README.md`.
- The Python 3.12 environment is already installed at
  `/home/user/software/venv/bin/python`. Offline wheels and
  `/home/user/software/setup_env.sh` are also available to recreate it.
- Use `/home/user/work/` for scratch work. Do not modify files under
  `/home/user/input/`.

## Deliverable

Save `/home/user/output/mandarin.json` as a single UTF-8 JSON object mapping each
clip's name **without its extension** (for example, `"clip_001"`) to its Mandarin
text as a JSON string. Include all 100 clips.

Only this JSON file is required; keep intermediate work outside the output
directory. Outputs may not contain symbolic links: copy every needed file into
the output directory instead of linking to it.
