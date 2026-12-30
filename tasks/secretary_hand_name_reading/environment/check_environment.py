import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image


def main():
    assert sys.version_info[:2] == (3, 10), sys.version
    expected = {
        "numpy": "1.26.4",
        "scipy": "1.13.1",
        "PIL": "10.4.0",
        "cv2": "4.10.0",
        "skimage": "0.24.0",
    }
    versions = {}
    for module, version in expected.items():
        versions[module] = importlib.import_module(module).__version__
        assert versions[module] == version, versions
    imagemagick = subprocess.check_output(["convert", "-version"], text=True)
    assert "ImageMagick 6." in imagemagick, imagemagick
    assert shutil.which("identify")
    assert shutil.which("tesseract") is None
    assert shutil.which("ocrmypdf") is None
    expected_ids = {
        "La2", "La13", "La17", "La52", "La851", "La868", "Lb209",
        "Ld477", "Ld1032", "Le640", "Le641", "Le687", "Xc61-137",
    }
    paths = sorted(Path("/home/user/input").glob("*.png"))
    assert {path.stem for path in paths} == expected_ids
    dimensions = {}
    for path in paths:
        with Image.open(path) as image:
            image.load()
            assert image.mode in {"RGB", "RGBA"}, (path.name, image.mode)
            dimensions[path.name] = image.size
    assert Path("/home/user/input/README.md").is_file()
    assert Path("/home/user/output").is_dir()
    print(json.dumps({"python": sys.version, "libraries": versions,
                      "imagemagick": imagemagick.splitlines()[0],
                      "crops": dimensions}, sort_keys=True))


if __name__ == "__main__":
    main()
