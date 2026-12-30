import importlib.metadata
import json
import os
from pathlib import Path
import pwd
import tempfile

import librosa
import mido
import mir_eval
import music21
import numpy as np
import pretty_midi
import scipy
import soundfile
import torch
import torchaudio
from basic_pitch import ICASSP_2022_MODEL_PATH
from basic_pitch.inference import Model, predict
from demucs.pretrained import get_model


def main():
    assert os.geteuid() == pwd.getpwnam("user").pw_uid
    cache = Path(os.environ["NUMBA_CACHE_DIR"])
    assert cache == Path("/home/user/.cache/numba")
    model = Model(ICASSP_2022_MODEL_PATH)
    separated = get_model("htdemucs")
    assert separated.sources == ["drums", "bass", "other", "vocals"]
    assert Path(os.environ["SOUNDFONT"]).is_file()
    manifest = json.loads(Path("/home/user/input/manifest.json").read_text())
    assert len(manifest["tracks"]) == 12
    for spec in manifest["tracks"].values():
        samples, sample_rate = librosa.load(Path("/home/user/input") / spec["file"], sr=None, duration=0.25)
        assert sample_rate == 44100 and len(samples) > 0
    samples, sample_rate = librosa.load("/home/user/input/track_01.mp3", sr=22050, duration=6)
    spectrum = librosa.stft(samples)
    assert spectrum.size and np.isfinite(spectrum).all()
    with tempfile.TemporaryDirectory(dir=cache) as temporary:
        audio_path = Path(temporary) / "real-audio.wav"
        soundfile.write(audio_path, samples, sample_rate)
        prediction, midi, notes = predict(audio_path, model_or_model_path=model)
    assert prediction and all(np.isfinite(value).all() for value in prediction.values())
    assert midi.instruments and notes
    for location in (cache, Path(os.environ["MPLCONFIGDIR"])):
        assert all(path.stat().st_uid == os.geteuid() and os.access(path, os.W_OK)
                   for path in [location, *location.rglob("*")])
    versions = {package: importlib.metadata.version(package) for package in [
        "basic-pitch", "demucs", "torch", "torchaudio", "numpy", "scipy", "tflite-runtime"
    ]}
    print(json.dumps({"versions": versions, "uid": os.geteuid(), "numba_cache": str(cache),
                      "stft_shape": list(spectrum.shape), "inferred_notes": len(notes)}))


if __name__ == "__main__":
    main()
