"""Every machine and its sign, for choosing one to edit."""

from collections.abc import Iterable
from dataclasses import dataclass

from django.core.cache import cache

from signs.flipfix import Machine, fetch_machines
from signs.machines import why_incomplete
from signs.problems import MachineDataError
from signs.sign_text import sign_text_problems
from signs.web.machines.models import SignContent

MACHINES_CACHE_KEY = "flipfix-machines"
MACHINES_CACHE_SECONDS = 60


@dataclass(frozen=True)
class MachineRow:
    asset_id: str
    name: str
    location: str | None
    sign: SignContent | None
    not_ready: str | None

    @property
    def search_text(self) -> str:
        title = self.sign.title if self.sign else ""
        return " ".join(filter(None, [self.asset_id, self.name, title, self.location])).lower()


@dataclass(frozen=True)
class MachineGroup:
    title: str
    rows: list[MachineRow]


@dataclass(frozen=True)
class MachineList:
    groups: list[MachineGroup]
    flipfix_error: str | None = None
    ready_on_floor: int = 0
    on_floor: int = 0


def flipfix_machines() -> list[Machine]:
    """FlipFix's machines, kept a minute so every page doesn't wait on FlipFix."""
    machines: list[Machine] | None = cache.get(MACHINES_CACHE_KEY)
    if machines is None:
        machines = fetch_machines()
        cache.set(MACHINES_CACHE_KEY, machines, MACHINES_CACHE_SECONDS)
    return machines


def find_machine(asset_id: str) -> Machine | None:
    """The FlipFix machine with this asset id, or None if FlipFix doesn't know it or can't say."""
    try:
        machines = flipfix_machines()
    except MachineDataError:
        return None
    return next((m for m in machines if m.asset_id == asset_id), None)


def why_not_ready(sign: SignContent | None) -> str | None:
    """Why a sign couldn't be printed yet, or None if it could."""
    if sign is None:
        return "no sign yet"
    columns = sign.columns()
    if reason := why_incomplete(columns):
        return reason
    problems = sign_text_problems(columns)
    return problems[0].message if problems else None


def machine_list() -> MachineList:
    """FlipFix's machines, grouped by where they are, each with its sign.

    Signs whose asset id FlipFix doesn't know get their own group, since they're
    probably typos. If FlipFix can't be reached, every sign is still listed.
    """
    signs = {sign.asset_id: sign for sign in SignContent.objects.all()}
    try:
        machines = flipfix_machines()
    except MachineDataError as error:
        return MachineList(
            [MachineGroup("Signs", [sign_row(sign) for sign in signs.values()])], str(error)
        )

    def rows(chosen: Iterable[Machine]) -> list[MachineRow]:
        return sorted(
            (machine_row(machine, signs.get(machine.asset_id)) for machine in chosen),
            key=lambda row: row.name.casefold(),
        )

    floor = rows(m for m in machines if m.is_on_floor)
    known = {machine.asset_id for machine in machines}
    return MachineList(
        [
            MachineGroup("On the floor", floor),
            MachineGroup("Off the floor", rows(m for m in machines if m.is_off_floor)),
            MachineGroup(
                "Somewhere FlipFix doesn't say",
                rows(m for m in machines if not (m.is_on_floor or m.is_off_floor)),
            ),
            MachineGroup(
                "Not in FlipFix",
                [sign_row(sign) for asset_id, sign in signs.items() if asset_id not in known],
            ),
        ],
        ready_on_floor=sum(row.not_ready is None for row in floor),
        on_floor=len(floor),
    )


def machine_row(machine: Machine, sign: SignContent | None) -> MachineRow:
    return MachineRow(machine.asset_id, machine.name, machine.location, sign, why_not_ready(sign))


def sign_row(sign: SignContent) -> MachineRow:
    return MachineRow(sign.asset_id, sign.title, None, sign, why_not_ready(sign))
