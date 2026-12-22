"""Saving a sign, so that two editors can't overwrite each other unknowingly."""

from collections.abc import Mapping

from django.db import IntegrityError, transaction

from signs.web.accounts.models import User
from signs.web.machines.models import FIELD_COLUMNS, SignContent, SignRevision


class EditConflictError(Exception):
    """The sign changed after the editor opened it."""

    def __init__(self, current: SignContent) -> None:
        super().__init__(f"{current.asset_id} has changed since you opened it")
        self.current = current


def save_sign(
    asset_id: str,
    values: Mapping[str, str],
    base_version: int,
    *,
    saved_by: User | None,
    note: str = "",
) -> SignRevision | None:
    """Save the sign's new content as its next revision, or None if nothing changed.

    `base_version` is the version the editor started from, 0 for a sign with no content
    yet. If the sign has moved on since, nothing is saved and `EditConflictError` says so.
    """
    unknown = values.keys() - FIELD_COLUMNS.keys()
    if unknown:
        raise ValueError(f"Not sign fields: {', '.join(sorted(unknown))}")
    with transaction.atomic():
        sign = SignContent.objects.select_for_update().filter(asset_id=asset_id).first()
        if sign is None:
            sign = SignContent(asset_id=asset_id)
        if sign.version != base_version:
            raise EditConflictError(sign)
        changed = {f: v for f, v in values.items() if getattr(sign, f) != v}
        if sign.pk is not None and not changed:
            return None
        for field, value in changed.items():
            setattr(sign, field, value)
        sign.version += 1
        try:
            # Its own savepoint, so a sign someone else just created can be read back.
            with transaction.atomic():
                sign.save()
        except IntegrityError:
            raise EditConflictError(SignContent.objects.get(asset_id=asset_id)) from None
        return SignRevision.objects.create(
            sign=sign, number=sign.version, content=sign.columns(), saved_by=saved_by, note=note
        )
