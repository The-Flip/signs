from pathlib import Path

import pytest
from defusedxml import ElementTree

from signs.problems import Problem, ProblemKind
from signs.svg import check_svg_images, length_in_inches, suffix_ids

XLINK_NS = "http://www.w3.org/1999/xlink"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
XLINK = f'xmlns:xlink="{XLINK_NS}"'
INKSCAPE = f'xmlns:inkscape="{INKSCAPE_NS}"'


def write_svg(tmp_path: Path, href: str) -> Path:
    path = tmp_path / "sign.svg"
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" {XLINK}><image xlink:href="{href}"/></svg>'
    )
    return path


def test_missing_linked_image_is_reported(tmp_path: Path) -> None:
    svg = write_svg(tmp_path, "logo.png")

    assert check_svg_images(svg) == [Problem(ProblemKind.IMAGE, "Image not found: logo.png")]


def test_linked_image_next_to_the_svg_passes(tmp_path: Path) -> None:
    (tmp_path / "my logo.png").touch()
    svg = write_svg(tmp_path, "my%20logo.png")

    assert check_svg_images(svg) == []


def test_file_url_is_resolved(tmp_path: Path) -> None:
    logo = tmp_path / "logo.png"
    logo.touch()
    svg = write_svg(tmp_path, f"file://{logo}")

    assert check_svg_images(svg) == []


def test_embedded_image_passes(tmp_path: Path) -> None:
    svg = write_svg(tmp_path, "data:image/png;base64,AAAA")

    assert check_svg_images(svg) == []


@pytest.mark.parametrize("href", ["https://example.com/logo.png", "C:/Users/me/logo.png"])
def test_image_that_is_not_a_local_file_is_reported(tmp_path: Path, href: str) -> None:
    svg = write_svg(tmp_path, href)

    assert check_svg_images(svg) == [Problem(ProblemKind.IMAGE, f"Image not found: {href}")]


def write_svg_with_both_links(tmp_path: Path, href: str, xlink_href: str) -> Path:
    path = tmp_path / "sign.svg"
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" {XLINK}>'
        f'<image href="{href}" xlink:href="{xlink_href}"/></svg>'
    )
    return path


def test_href_wins_over_xlink_href(tmp_path: Path) -> None:
    (tmp_path / "old.png").touch()
    svg = write_svg_with_both_links(tmp_path, "new.png", "old.png")

    assert check_svg_images(svg) == [Problem(ProblemKind.IMAGE, "Image not found: new.png")]


def test_empty_href_is_reported_even_with_a_good_xlink_href(tmp_path: Path) -> None:
    (tmp_path / "old.png").touch()
    svg = write_svg_with_both_links(tmp_path, "", "old.png")

    assert check_svg_images(svg) == [Problem(ProblemKind.IMAGE, "Image not found: ")]


def test_suffixed_copy_keeps_its_references_inside_itself() -> None:
    copy = ElementTree.fromstring(
        f'<g xmlns="http://www.w3.org/2000/svg" {XLINK} {INKSCAPE}>'
        '<clipPath id="clip"/><text id="serial"/>'
        '<rect clip-path="url(&quot;#clip&quot;)"/><use xlink:href="#serial"/>'
        '<path inkscape:path-effect="#clip;#shared"/>'
        "</g>"
    )

    suffix_ids(copy, "-pass2")

    clip, text, rect, use, path = list(copy)
    assert [clip.get("id"), text.get("id")] == ["clip-pass2", "serial-pass2"]
    assert rect.get("clip-path") == 'url("#clip-pass2")'
    assert use.get(f"{{{XLINK_NS}}}href") == "#serial-pass2"
    assert path.get(f"{{{INKSCAPE_NS}}}path-effect") == "#clip-pass2;#shared"


def test_suffixing_leaves_colors_and_outside_references_alone() -> None:
    copy = ElementTree.fromstring(
        '<g xmlns="http://www.w3.org/2000/svg">'
        '<rect id="abc" fill="#abc" style="fill:url(#gradient);stroke:#abc"/>'
        "</g>"
    )

    suffix_ids(copy, "-pass2")

    [rect] = list(copy)
    assert rect.get("fill") == "#abc"
    assert rect.get("style") == "fill:url(#gradient);stroke:#abc"


@pytest.mark.parametrize(
    ("length", "inches"),
    [("8.5in", 8.5), ("816", 8.5), ("816px", 8.5), ("215.9mm", 8.5), ("612pt", 8.5)],
)
def test_lengths_convert_to_inches(length: str, inches: float) -> None:
    assert length_in_inches(length) == pytest.approx(inches)


@pytest.mark.parametrize("length", [None, "", "100%", "8.5furlongs", "1.2.3in"])
def test_lengths_that_arent_absolute_have_no_size(length: str | None) -> None:
    assert length_in_inches(length) is None
