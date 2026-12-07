from pathlib import Path

import pytest
from PIL import Image, ImageDraw


@pytest.fixture
def signature(tmp_path: Path) -> Path:
    """A 300 x 60 scan of a signature: black ink on white paper."""
    image = Image.new("RGB", (300, 60), "white")
    ImageDraw.Draw(image).line([(10, 50), (60, 10), (110, 50), (160, 10), (290, 40)], "black", 3)
    path = tmp_path / "signature.png"
    image.save(path)
    return path
