"""Keys for the web APIs the CLI reads, which come from the environment."""

import os
import re

from signs.problems import MachineDataError

VALID_API_KEY = re.compile(r"[!-~]+")


def read_api_key(variable: str, purpose: str) -> str:
    """Return the key in `variable`, refusing one that can't go in a header.

    httpx quotes a bad header in its error, which would print the key.
    """
    api_key = os.environ.get(variable, "").strip()
    if not api_key:
        raise MachineDataError(f"Set {variable} to {purpose}")
    if not VALID_API_KEY.fullmatch(api_key):
        raise MachineDataError(f"{variable} has characters an API key can't contain")
    return api_key
