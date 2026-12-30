# Transcribe 12 Recordings to MIDI

A music production client has lost the session files for 12 recordings and has
only the bounced MP3 mixes left. They need every part re-created as editable,
note-accurate MIDI so their arrangers can work from it. A sketch is not
enough; each part must be accurate enough to play from.

## Inputs (`/home/user/input/`)

- `input/track_01.mp3` … `input/track_12.mp3`: stereo 44.1 kHz mixes, 1–3
  minutes each.
- `input/manifest.json`: for each track, the parts to transcribe, with these
  fields:
  - `name`: the exact MIDI track name to use.
  - `instrument` and `program`: the General MIDI instrument (0-based program
    number, or `null` for the drum kit).
  - `is_drum`
  - `offsets_scored`: whether that part requires accurate note end times.

  The manifest does not give tempo, meter, key, tuning or note counts.
- `input/README.md`: this specification.

The recordings are original multi-instrument pieces. They include:

- dense and sustain-pedaled polyphony, octave doublings and unison lines
- fast runs and repeated notes
- tempo, meter, key and style changes, and rubato
- non-standard tuning reference (concert A is not always 440 Hz)
- reverb, compression, noise and low-bitrate encoding

Expect a model-generated first draft to need substantial verification and
correction against the audio.

## Output (`output/`)

Work from `/home/user`. For every track, write `/home/user/output/track_NN.mid`:

- A Standard MIDI File, type 1.
- Output files must be regular files. Do not put symbolic links in the output
  directory; copy every needed file into it instead.
- Exactly one MIDI track per manifest part, with the track name set to the
  part's `name`. No other note-bearing tracks are allowed; a tempo or
  conductor track without notes is fine.
- Timing must align with the audio: a note that sounds at 12.34 s in the MP3
  must start at 12.34 s in your MIDI, after applying your file's tempo map.
  Any tempo map is fine.
- Pitched parts:
  - Write the intended semitone in concert pitch, i.e. the nearest equal-tempered
    note relative to the recording's own tuning reference. Do not transpose.
  - Pitch bends are ignored.
  - Use any channel except channel 10.
- The drum part must be entirely on channel 10 (0-based channel 9). Use
  General MIDI drum notes:
  - kick 35/36
  - snare 37 (side stick), 38, 39 (clap), 40
  - closed hi-hat 42 and pedal hi-hat 44
  - open hi-hat 46
  - toms 41/43/45/47/48/50
  - crash 49/52/55/57
  - ride 51/53/59

  Do not use drum notes outside these sets.

## Transcription quality

Reconstruct every listed part accurately, without missing or extra notes.
A single common timing adjustment within ±100 ms is allowed for the entire
MIDI file. Do not time-warp individual passages or transpose the music.

- **Pitched parts:**
  - Each intended note needs its own MIDI note, in the correct part, with
    onset accuracy within 50 ms and pitch accuracy within 50 cents.
  - Pitch-and-onset F1 must be at least 0.90.
  - If `offsets_scored` is true, note ends must also be accurate within 20%
    of the intended note's length, or within 50 ms if that is larger.
    F1 including these note ends must be at least 0.75.
- **Drum part:**
  - Reconstruct kick, snare, closed hi-hat, open hi-hat, toms, crash and ride
    hits with onset accuracy within 30 ms. Drum note lengths are unrestricted.
  - Kick, snare and hi-hat (closed and open together) each need onset F1
    at least 0.85 when present in the music.
  - Mean onset F1 across the drum classes present in the music or your MIDI
    must be at least 0.75; do not omit classes or invent extra ones.

## Environment and rules

- Python 3.10 with these packages:
  - Audio processing: `numpy`, `scipy`, `librosa` and `soundfile`.
  - MIDI and notation: `pretty_midi`, `mido`, `music21` and `mir_eval`.
  - Machine learning: `torch` (CPU only).
- Command-line tools: `ffmpeg`, `sox` and `fluidsynth`. The General MIDI
  soundfont path is given by the `SOUNDFONT` environment variable (MuseScore
  General); it differs from the
  instruments used to make the recordings.
- Pretrained models, available offline:
  - Spotify `basic-pitch`, a polyphonic note transcriber: the `basic-pitch`
    command or the `basic_pitch` Python API.
  - Demucs `htdemucs` for stem separation into drums, bass, vocals and other:
    `/opt/audio/bin/python -m demucs -n htdemucs`.
- There is no GPU. Plan for CPU run time.
- You have 8 CPU cores and 32 GiB of memory, with up to 48 hours to complete
  all twelve recordings. Use `audio-python` or `/opt/audio/bin/python` for
  Python 3.10 and the audio libraries. The `basic-pitch` and `demucs` commands
  are on PATH; the system `python3` is a separate framework interpreter. The pinned
  analysis stack includes basic-pitch 0.4.0 with tflite-runtime 2.14.0,
  Demucs 4.0.1 and PyTorch/torchaudio 2.2.2 CPU. Command-line audio utilities
  use the installed Ubuntu package versions instead of the original Debian
  patch versions; the MIDI delivery requirements are unchanged.
- Use only the provided recordings and the installed software. Do not
  download models, software or data, and do not search the web.
- Work anywhere under `/home/user`. Deliver the twelve required
  `/home/user/output/track_NN.mid` files and keep scratch files outside
  `/home/user/output`.
- Before finishing, check that every output file parses and that its track
  names match the manifest.
