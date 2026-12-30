"""Asset-free grading regressions: python -m unittest discover -s tests."""

import tempfile
import unittest
from base64 import b64decode
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from uvrepro import review
from uvrepro.appearance import colour_fidelity
from uvrepro.bundle import read_bundle, read_obj
from uvrepro.evaluate import evaluate
from uvrepro.render import VIEWS


OBJ = """mtllib material.mtl
v 0 0 0
v 1 0 0
v 1 1 0
v 0 1 0
vt 0 0
vt 1 0
vt 1 1
vt 0 1
vn 0 0 1
usemtl Paint
f 1/1/1 2/2/1 3/3/1
f 3/3/1 4/4/1 1/1/1
"""
MTL = "newmtl Paint\nmap_Kd textures/base.png\n"


class GradingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.assets = self.root / "assets"
        self.submission = self.root / "original"
        for folder in (self.assets / "reference", self.submission):
            (folder / "textures").mkdir(parents=True)
            Image.new("RGB", (10, 10), "red").save(folder / "textures/base.png")
            (folder / "singing.obj").write_text(OBJ)
            (folder / "material.mtl").write_text(MTL)

    def submit(self, obj, mtl):
        (self.submission / "singing.obj").write_text(obj)
        (self.submission / "material.mtl").write_text(mtl)

    def score(self, reviewer):
        return evaluate(self.submission, self.assets, self.root / "work", reviewer)

    def test_relocated_export(self):
        self.submit(OBJ.replace("Paint", "Cloth").replace("vn 0 0 1", "vn 1 0 0"),
                    "newmtl Cloth\nillum 7\nmap_Kd -s 1 1 1 .\\Textures\\BASE.png\n"
                    "newmtl Unused\nmap_Kd missing.png\n")
        self.submission = self.submission.rename(self.root / "moved")
        self.assertEqual(read_bundle(self.submission).textures["Cloth"], self.submission / "textures/base.png")

        def scene_views(scene, output):
            self.assertEqual(read_obj(scene).normals.tolist(), [[0, 0, 1]])
            return dict.fromkeys(VIEWS, scene.parent / "m0.png")

        reviewer = Mock(return_value={**dict.fromkeys(review.QUESTIONS, True), "reason": "Match"})
        with patch("uvrepro.evaluate.render", side_effect=scene_views):
            result = self.score(reviewer)
            self.assertEqual(result["reward"], 1)
            prompt, schema, paths = reviewer.call_args.args
            self.assertIn("independently", prompt)
            self.assertEqual(schema, review.SCHEMA)
            self.assertEqual(list(result["judge_pairs_png_base64"]), list(VIEWS))
            for view, path in zip(VIEWS, paths, strict=True):
                self.assertEqual(b64decode(result["judge_pairs_png_base64"][view]), Path(path).read_bytes())
            reviewer.return_value.update(no_artifacts=False, reason="Streak in front view")
            self.assertEqual(self.score(reviewer)["reward"], 0.8833)

    def test_broken_links_keep_uv_only(self):
        library = self.submission / "material.mtl"
        texture = self.submission / "textures/base.png"
        cases = [
            (OBJ.replace("mtllib material.mtl", ""), MTL, "mtllib"),
            (OBJ.replace("material.mtl", "missing.mtl"), MTL, "mtllib"),
            (OBJ.replace("material.mtl", str(library)), MTL, "mtllib"),
            (OBJ.replace("usemtl Paint", ""), MTL, "usemtl"),
            (OBJ.replace("Paint", "Other"), MTL, "usemtl"),
            (OBJ.replace("f 3/3", "usemtl Other\nf 3/3"), MTL + f"newmtl Other\nmap_Kd {texture}\n", "map_Kd"),
        ]
        (texture.parent / "bad.png").write_bytes(b"not an image")
        for path in (str(texture), r"C:\textures\base.png", "../original/textures/base.png",
                     "textures/missing.png", "textures/bad.png"):
            cases.append((OBJ, MTL.replace("textures/base.png", path), "map_Kd"))
        self.submission = self.submission.rename(self.root / "moved")
        reviewer = Mock()
        with patch("uvrepro.evaluate.render") as renderer:
            for obj, mtl, problem in cases:
                with self.subTest(obj=obj, mtl=mtl):
                    self.submit(obj, mtl)
                    result = self.score(reviewer)
                    self.assertIn(problem, result["appearance_invalid"])
                    self.assertEqual((result["uv_fidelity"], result["appearance"], result["reward"]), (1, 0, 0.5))
            renderer.assert_not_called()
            reviewer.assert_not_called()

    def test_colour_cutoffs_and_unscored_diagnostics(self):
        reference = self.root / "reference.png"
        candidate = self.root / "candidate.png"
        image = Image.new("RGBA", (101, 1), "black")
        image.putpixel((100, 0), (0, 0, 0, 0))
        image.save(reference)
        for matches, gate, credit in [(74, False, 0), (75, True, 0), (85, True, 0.5),
                                      (95, True, 1), (99, True, 1), (100, True, 1)]:
            with self.subTest(matches=matches):
                frame = image.copy()
                frame.paste("white", (matches, 0, 101, 1))
                frame.save(candidate)
                result = colour_fidelity(dict.fromkeys(VIEWS, reference), dict.fromkeys(VIEWS, candidate))
                self.assertEqual((result["colour_gate"], result["render_score"]), (gate, credit))
                for view in VIEWS:
                    diagnostic = result["colour_diagnostics_per_view"][view]
                    self.assertEqual(diagnostic["model_pixels"], 100)
                    self.assertEqual(diagnostic["pixels_over_delta_e_limit"], 100 - matches)
                    self.assertAlmostEqual(diagnostic["mean_delta_e"], 100 - matches, places=3)


if __name__ == "__main__":
    unittest.main()
