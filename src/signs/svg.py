"""Read, edit and write Inkscape SVG templates, and check what they link to."""

import re
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import register_namespace

from defusedxml import DefusedXmlException, ElementTree

from signs.problems import Problem, ProblemKind, RenderError

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element

NAMESPACES = {
    "": "http://www.w3.org/2000/svg",
    "inkscape": "http://www.inkscape.org/namespaces/inkscape",
    "sodipodi": "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd",
    "xlink": "http://www.w3.org/1999/xlink",
}
SVG_G = f"{{{NAMESPACES['']}}}g"
XLINK_HREF = f"{{{NAMESPACES['xlink']}}}href"
INKSCAPE_LABEL = f"{{{NAMESPACES['inkscape']}}}label"
INKSCAPE_PATH_EFFECT = f"{{{NAMESPACES['inkscape']}}}path-effect"
PX_PER_INCH = 96
UNITS_PER_INCH = {
    "in": 1,
    "": PX_PER_INCH,
    "px": PX_PER_INCH,
    "pt": 72,
    "pc": 6,
    "mm": 25.4,
    "cm": 2.54,
}
URL_REFERENCE = re.compile(r"""url\(\s*(['"]?)#([^'")\s]+)\1\s*\)""")

# ElementTree's namespace prefixes are process-wide. Registering Inkscape's own keeps the
# SVG files we write readable in Inkscape's XML editor, rather than full of ns0 and ns1.
for prefix, uri in NAMESPACES.items():
    register_namespace(prefix, uri)


def local_name(element: Element) -> str:
    return element.tag.rpartition("}")[2]


def parse_svg(svg_path: Path) -> Element:
    try:
        return ElementTree.fromstring(svg_path.read_bytes())
    except (ElementTree.ParseError, DefusedXmlException) as error:
        raise RenderError(f"Can't read SVG file {svg_path}: {error}") from error


def write_svg(root: Element, dest: Path) -> None:
    try:
        dest.write_text(ElementTree.tostring(root, encoding="unicode"), encoding="utf-8")
    except OSError as error:
        raise RenderError(f"Could not write {dest}: {error}") from error


def length_in_inches(length: str | None) -> float | None:
    """Convert an SVG length such as `8.5in` or `816`, or return None if it isn't one."""
    match = re.fullmatch(r"\s*(\d+(?:\.\d*)?|\.\d+)\s*([a-z]*)\s*", length or "")
    if match is None or match[2] not in UNITS_PER_INCH:
        return None
    return float(match[1]) / UNITS_PER_INCH[match[2]]


def suffix_ids(element: Element, suffix: str) -> None:
    """Make a copy's ids unique, keeping its references to them pointing inside the copy.

    References are links, `url(#...)` and Inkscape path effects. References to ids outside
    the copy, such as shared definitions, are left alone. CSS in `<style>` isn't rewritten.
    """
    ids = {descendant.get("id") for descendant in element.iter()} - {None}

    def suffixed(reference: str) -> str:
        return f"{reference}{suffix}" if reference in ids else reference

    def suffixed_url(match: re.Match[str]) -> str:
        quote, reference = match[1], match[2]
        return f"url({quote}#{suffixed(reference)}{quote})"

    for descendant in element.iter():
        for name, value in list(descendant.attrib.items()):
            if name == "id":
                new = suffixed(value)
            elif name in ("href", XLINK_HREF) and value.startswith("#"):
                new = f"#{suffixed(value[1:])}"
            elif name == INKSCAPE_PATH_EFFECT:
                new = ";".join(
                    f"#{suffixed(ref[1:])}" if ref.startswith("#") else ref
                    for ref in value.split(";")
                )
            else:
                new = URL_REFERENCE.sub(suffixed_url, value)
            descendant.set(name, new)


def absolute_image_links(root: Element, svg_path: Path) -> None:
    """Rewrite relative image links to point at the same files from anywhere."""
    for element in root.iter():
        if local_name(element) != "image":
            continue
        for name in ("href", XLINK_HREF):
            link = urlsplit(element.get(name, ""))
            if link.path and not link.scheme:
                element.set(name, (svg_path.parent / unquote(link.path)).resolve().as_uri())


def is_image_available(href: str, svg_path: Path) -> bool:
    """Say whether an image link is embedded or points to a local file that exists.

    Any other scheme counts as missing. That covers web links, which would make a sign
    depend on a remote server, and Windows paths, whose drive letter reads as a scheme.
    """
    link = urlsplit(href)
    if link.scheme == "data":
        return True
    if link.scheme == "file":
        return Path(unquote(link.path)).is_file()
    return not link.scheme and (svg_path.parent / unquote(link.path)).is_file()


def check_svg_images(svg_path: Path) -> list[Problem]:
    problems = []
    for element in parse_svg(svg_path).iter():
        href = element.get("href", element.get(XLINK_HREF))
        is_image = local_name(element) == "image"
        if is_image and href is not None and not is_image_available(href, svg_path):
            problems.append(Problem(ProblemKind.IMAGE, f"Image not found: {href}"))
    return problems
