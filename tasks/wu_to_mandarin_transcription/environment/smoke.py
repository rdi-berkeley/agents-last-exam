import importlib.metadata
import json
import os
from pathlib import Path
import sys
import wave

import sherpa_onnx
import soundfile
import torch
from allosaurus.app import read_recognizer


def main():
    assert sys.version_info[:2] == (3, 12)
    assert importlib.metadata.version('sherpa-onnx') == '2.0.0'
    assert importlib.metadata.version('allosaurus') == '1.0.2'
    torch.set_num_threads(4)
    root = Path('/home/user')
    clips = sorted((root / 'input/clips').glob('*.wav'))
    demos = sorted((root / 'input/demos').glob('*.wav'))
    assert len(clips) == 100 and len(demos) == 500
    approved = json.loads((root / 'input/demos/mandarin.json').read_text())
    assert set(approved) == {demo.stem for demo in demos}
    assert all(isinstance(text, str) and text for text in approved.values())
    for recording in clips + demos:
        with wave.open(str(recording)) as audio:
            assert audio.getframerate() == 16000 and audio.getnchannels() == 1
        assert not os.access(recording, os.W_OK)
    assert not os.access(root / 'input/demos/mandarin.json', os.W_OK)
    assert os.access(root / 'output', os.W_OK)
    models = root / 'software/models'
    paraformer = models / 'sherpa-onnx-paraformer-zh-small-2024-03-09'
    recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
        paraformer=str(paraformer / 'model.int8.onnx'),
        tokens=str(paraformer / 'tokens.txt'),
        num_threads=4,
    )
    samples, sample_rate = soundfile.read(clips[0], dtype='float32')
    stream = recognizer.create_stream()
    stream.accept_waveform(sample_rate, samples)
    recognizer.decode_stream(stream)
    assert isinstance(stream.result.text, str) and stream.result.text.strip()
    phones = read_recognizer('uni2005', alt_model_path=models)
    transcription = phones.recognize(str(demos[0]))
    assert isinstance(transcription, str) and transcription.strip()
    print(json.dumps({
        'clips': len(clips), 'demos': len(demos), 'sample_rate': sample_rate,
        'mandarin_recognizer': 'ok', 'phone_recognizer': 'ok',
        'input_read_only': True, 'output_writable': True,
    }))


if __name__ == '__main__':
    main()
