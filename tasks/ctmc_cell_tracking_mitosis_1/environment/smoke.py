import configparser
import os
from pathlib import Path
import socket

import cv2
import numpy as np
import scipy
import sklearn
import skimage
import torch
import torchvision
from cellpose import models
from ultralytics import YOLO


def deny_network(*args, **kwargs):
    raise RuntimeError("Offline smoke check attempted network access")


def main():
    socket.socket.connect = deny_network
    torch.set_num_threads(1)
    root = Path(__file__).resolve().parent
    lengths = {"MDBK-run07": 1824, "OK-run03": 1350, "CRE-BAG2-run03": 1652,
               "PL1Ut-run03": 1848, "3T3-run05": 2039}
    for sequence, expected in lengths.items():
        folder = root / "data" / sequence
        assert len(list((folder / "img1").glob("*.jpg"))) == expected
        assert {item.name for item in folder.iterdir()} == {"img1", "seqinfo.ini"}
        config = configparser.ConfigParser()
        config.read(folder / "seqinfo.ini")
        assert config.getint("Sequence", "seqLength") == expected
    for sequence in ("A-10-run07", "LLC-MK2-run07", "U2O-S-run05"):
        assert (root / "examples" / sequence / "gt" / "gt.txt").stat().st_size > 0
        assert (root / "examples" / sequence / "gt" / "man_track.txt").is_file()
    image = cv2.imread(str(root / "data/MDBK-run07/img1/000001.jpg"))
    assert image.shape[:2] == (320, 400)
    YOLO(str(root / "weights/yolo11n.pt")).predict(image, device="cpu", imgsz=416, verbose=False)
    for name in ("cyto3", "cyto2", "nuclei"):
        model = models.CellposeModel(gpu=False, model_type=name)
        if name == "cyto3":
            model.eval(image, diameter=30, channels=[0, 0])
    torchvision.models.resnet18(weights="IMAGENET1K_V1")
    torchvision.models.resnet50(weights="IMAGENET1K_V2")
    torchvision.models.detection.fasterrcnn_resnet50_fpn_v2(weights="DEFAULT")
    assert torch.version.cuda is None
    print("Offline image smoke passed: inputs, imports, YOLO, Cellpose, torchvision, CPU-only")


if __name__ == "__main__":
    main()
