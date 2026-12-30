import hashlib
import io
import json
import os
import shutil
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright


def main():
    assert os.getuid() != 0, "Oracle must exercise the solver's unprivileged account."
    assert sys.version_info >= (3, 12)
    assert shutil.which("chromium")
    assert os.access("/tmp", os.W_OK)
    image_path = Path("/home/user/input/OSINT_map.png")
    digest = hashlib.sha256(image_path.read_bytes()).hexdigest()
    assert digest == "5a0a6f3a23c5d4dc082bf8d20834775b1efe63624e8955f66e8643bd874536cb"
    with Image.open(image_path) as image:
        image.load()
        dimensions = image.size
    assert dimensions == (1408, 1312)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=False, args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        page = browser.new_page()
        response = page.goto(
            "https://www.openstreetmap.org/",
            wait_until="domcontentloaded",
            timeout=60000,
        )
        assert response is not None and response.ok
        title = page.title()
        assert "OpenStreetMap" in title
        tile = page.request.get(
            "https://services.arcgisonline.com/ArcGIS/rest/services/"
            "World_Imagery/MapServer/tile/0/0/0",
            timeout=60000,
        )
        assert tile.ok
        with Image.open(io.BytesIO(tile.body())) as world_imagery:
            world_imagery.load()
            tile_dimensions = world_imagery.size
        assert tile_dimensions == (256, 256)
        print(json.dumps({
            "input_sha256": digest,
            "input_dimensions": dimensions,
            "python": sys.version.split()[0],
            "browser_version": browser.version,
            "headed_browser": True,
            "map_page_title": title,
            "global_satellite_tile_dimensions": tile_dimensions,
            "unprivileged_user": True,
            "output_parent_writable": True,
        }))
        browser.close()


if __name__ == "__main__":
    main()
