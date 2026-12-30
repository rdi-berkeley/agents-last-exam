from pathlib import Path
import sys

import cv2
import numpy as np
import onnxruntime as ort

from crack_probability import neural_response


class LocalRunner:
    def __init__(self, checkpoint):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(checkpoint), options, providers=["CPUExecutionProvider"]
        )

    def setInput(self, inputs):
        self.inputs = inputs

    def forward(self):
        return self.session.run(["logits"], {"image": self.inputs})[0]


def main():
    photos, model, output = map(Path, sys.argv[1:])
    output.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(2)
    runner = LocalRunner(model)
    for photo in sorted(photos.glob("*.jpg")):
        response = neural_response(runner, cv2.imread(str(photo)))
        np.savez_compressed(output / (photo.stem + ".npz"), p=response)
        print(photo.name, response.shape, flush=True)


if __name__ == "__main__":
    main()
