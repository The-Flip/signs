from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from pypdf import PdfReader

from signs.crt61 import (
    SIGNATURE_BOX,
    Purchaser,
    Seller,
    crt61_values,
    default_output,
    fill_crt61,
    load_purchaser,
)
from signs.pdf_form import Stamp
from signs.problems import FormDataError

SELLER = Seller("Pinball Parts Co.", "100 Flipper Way", "Peoria", "IL", "61602")
PURCHASER = Purchaser(
    name="The Flip",
    address="1 Museum Row",
    city="Chicago",
    state="IL",
    zip="60640",
    account_id="4619-9810",
    signer="William Pietri",
    email="hello@example.org",
    phone="(312) 555-0100",
    signature=Path("/signatures/william.png"),
)
PURCHASER_TOML = {
    "name": "The Flip",
    "address": "1 Museum Row",
    "city": "Chicago",
    "state": "IL",
    "zip": "60640",
    "account_id": "4619-9810",
    "signer": "William Pietri",
    "email": "hello@example.org",
    "phone": "(312) 555-0100",
    "signature": "/signatures/william.png",
}


def write_purchaser(path: Path, values: dict[str, str]) -> Path:
    path.write_text("".join(f'{key} = "{value}"\n' for key, value in values.items()))
    return path


def test_certificate_names_seller_purchaser_signer_and_date(
    tmp_path: Path, signature: Path
) -> None:
    dest = tmp_path / "crt-61.pdf"

    purchaser = replace(PURCHASER, signature=signature)

    fill_crt61(SELLER, purchaser, date(2026, 12, 1), dest)

    text = PdfReader(dest).pages[0].extract_text()
    for value in ["Pinball Parts Co.", "100 Flipper Way", "Peoria", "61602", "1 Museum Row"]:
        assert value in text
    for value in ["The Flip", "William Pietri", "hello@example.org", "(312) 555-0100"]:
        assert value in text
    assert "4 6 1 9" in text
    assert "9 8 1 0" in text
    assert "1 2 0 1 2 0 2 6" in text


def test_certificate_is_a_full_blanket_for_a_registered_purchaser() -> None:
    values = crt61_values(SELLER, PURCHASER, date(2026, 12, 1))

    assert values.choices == {"11": "/1", "17": "/1"}


def test_certificate_leaves_the_property_and_percentage_blank() -> None:
    values = crt61_values(SELLER, PURCHASER, date(2026, 12, 1))

    blank = {"Describe 1", "Describe 2", "Describe 3", "Percentage", "Item"}
    assert not blank & values.text.keys()


def test_signature_goes_on_the_signature_line() -> None:
    values = crt61_values(SELLER, PURCHASER, date(2026, 12, 1))

    assert values.stamps == [Stamp("Signature", Path("/signatures/william.png"), SIGNATURE_BOX)]


def test_purchaser_details_load_from_toml(tmp_path: Path) -> None:
    path = write_purchaser(tmp_path / "purchaser.toml", PURCHASER_TOML)

    assert load_purchaser(path) == PURCHASER


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"email": "TODO"}, "email is not filled in"),
        ({"phone": "  "}, "phone is not filled in"),
        ({"account_id": "46199810"}, "account_id must look like 1234-5678, not 46199810"),
        ({"fax": "none"}, "unknown key fax"),
    ],
)
def test_unfinished_purchaser_details_are_refused(
    tmp_path: Path, change: dict[str, str], message: str
) -> None:
    path = write_purchaser(tmp_path / "purchaser.toml", PURCHASER_TOML | change)

    with pytest.raises(FormDataError, match=message):
        load_purchaser(path)


@pytest.mark.parametrize(
    ("written", "found"),
    [
        ("~/signature.png", Path.home() / "signature.png"),
        ("signatures/william.png", Path("signatures/william.png")),
    ],
)
def test_signature_path_may_start_from_home_or_the_purchaser_file(
    tmp_path: Path, written: str, found: Path
) -> None:
    path = write_purchaser(tmp_path / "purchaser.toml", PURCHASER_TOML | {"signature": written})

    assert load_purchaser(path).signature == tmp_path / found


def test_missing_purchaser_detail_is_refused(tmp_path: Path) -> None:
    values = {key: value for key, value in PURCHASER_TOML.items() if key != "zip"}
    path = write_purchaser(tmp_path / "purchaser.toml", values)

    with pytest.raises(FormDataError, match="missing zip"):
        load_purchaser(path)


def test_unreadable_purchaser_file_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "purchaser.toml"
    path.write_text("name = ")

    with pytest.raises(FormDataError, match="Could not read purchaser details"):
        load_purchaser(path)


def test_default_output_is_named_for_the_seller_and_date() -> None:
    seller = Seller("Marco Specialties, Inc.", "1 Main St", "Peoria", "IL", "61602")

    assert default_output(seller, date(2026, 12, 1)) == Path(
        "crt-61-marco-specialties-inc-2026-12-01.pdf"
    )
