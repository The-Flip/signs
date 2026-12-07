"""Illinois Form CRT-61, the Certificate of Resale, as a full blanket certificate.

Only the seller and the date change from one certificate to the next. The purchaser,
including where to find the signature image, comes from a data file.
"""

import re
import tomllib
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path

from signs.pdf_form import Box, FormTemplate, FormValues, Stamp, fill_form
from signs.problems import FormDataError

# Revision R-04/25 of the form, as IDOR publishes it
FORM = FormTemplate(
    path=Path(__file__).parent / "forms" / "crt-61.pdf",
    fields=frozenset(
        {
            "Name",
            "Address",
            "City",
            "State",
            "Zip",
            "Buyer Name",
            "Buyer Address",
            "Buyer City",
            "Buyer State",
            "Buyer Zip",
            "11",
            "Registration number",
            "Registration number 2",
            "Account/registration number",
            "Describe 1",
            "Describe 2",
            "Describe 3",
            "17",
            "Percentage",
            "Item",
            "Email",
            "6",
            "Phone Number",
            "Date",
            "Text7",
            "reset",
            "print",
        }
    ),
)

# The radio choices for a registered Illinois purchaser and a full blanket certificate
REGISTERED_PURCHASER = ("11", "/1")
FULL_BLANKET = ("17", "/1")

# On the "Purchaser's signature" line, clear of Step 6's text above it
SIGNATURE_BOX = Box(left=26, bottom=70, right=276, top=94)

ACCOUNT_ID = re.compile(r"\d{4}-\d{4}")
PLACEHOLDER = "TODO"


@dataclass(frozen=True)
class Seller:
    name: str
    address: str
    city: str
    state: str
    zip: str


@dataclass(frozen=True)
class Purchaser:
    name: str
    address: str
    city: str
    state: str
    zip: str
    account_id: str
    signer: str
    email: str
    phone: str
    signature: Path


def load_purchaser(path: Path) -> Purchaser:
    """Read the purchaser's details, refusing any that are missing or unfinished.

    The signature is an image path, which may start with `~` or be relative to the file.
    """
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise FormDataError(f"Could not read purchaser details from {path}: {error}") from error

    expected = [item.name for item in fields(Purchaser)]
    problems = [f"missing {key}" for key in expected if key not in data]
    problems += [f"unknown key {key}" for key in data if key not in expected]
    problems += [
        f"{key} is not filled in"
        for key in expected
        if key in data
        and (not isinstance(data[key], str) or data[key].strip() in ("", PLACEHOLDER))
    ]
    if not problems and not ACCOUNT_ID.fullmatch(data["account_id"]):
        problems.append(f"account_id must look like 1234-5678, not {data['account_id']}")
    if problems:
        raise FormDataError(f"Purchaser details in {path}: {'; '.join(problems)}")
    details = {key: data[key].strip() for key in expected}
    signature = path.parent / Path(details.pop("signature")).expanduser()
    return Purchaser(**details, signature=signature)


def crt61_values(seller: Seller, purchaser: Purchaser, signed_on: date) -> FormValues:
    account_first, account_second = purchaser.account_id.split("-")
    return FormValues(
        text={
            "Name": seller.name,
            "Address": seller.address,
            "City": seller.city,
            "State": seller.state,
            "Zip": seller.zip,
            "Buyer Name": purchaser.name,
            "Buyer Address": purchaser.address,
            "Buyer City": purchaser.city,
            "Buyer State": purchaser.state,
            "Buyer Zip": purchaser.zip,
            "Registration number": account_first,
            "Registration number 2": account_second,
            "6": purchaser.signer,
            "Email": purchaser.email,
            "Phone Number": purchaser.phone,
            # The form prints the slashes; its date field takes just the digits
            "Date": signed_on.strftime("%m%d%Y"),
        },
        choices=dict([REGISTERED_PURCHASER, FULL_BLANKET]),
        stamps=[Stamp("Signature", purchaser.signature, SIGNATURE_BOX)],
    )


def fill_crt61(seller: Seller, purchaser: Purchaser, signed_on: date, dest: Path) -> None:
    """Write a signed full blanket CRT-61 to `dest`, or raise without writing anything."""
    fill_form(FORM, crt61_values(seller, purchaser, signed_on), dest)


def default_output(seller: Seller, signed_on: date) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", seller.name.lower()).strip("-") or "seller"
    return Path(f"crt-61-{slug}-{signed_on.isoformat()}.pdf")
