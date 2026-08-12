from __future__ import annotations
from app.i18n import tr

from dataclasses import dataclass

from app.models.review_check import PLUGIN_VERIFY_CHECK_ID


@dataclass(frozen=True)
class ReviewCheckDefinition:
    check_id: str
    label: str
    category: str
    required: bool
    blocking: bool
    waivable: bool


class ReviewCheckCatalog:
    """Own stable identifiers for checks supported by the deployed worker.

    Registering another check requires adding its runner dispatch first.
    """

    def __init__(self, definitions: tuple[ReviewCheckDefinition, ...]):
        self._definitions = definitions
        self._by_id = {definition.check_id: definition for definition in definitions}
        if len(self._by_id) != len(definitions):
            raise ValueError("review check ids must be unique")

    def all(self) -> tuple[ReviewCheckDefinition, ...]:
        return self._definitions

    def require(self, check_id: str) -> ReviewCheckDefinition:
        normalized = check_id.strip()
        definition = self._by_id.get(normalized)
        if definition is None:
            raise ValueError(tr('api.auto.review_check_catalog.unknownAuditCheckValue', value1=normalized))
        return definition


review_check_catalog = ReviewCheckCatalog(
    (
        ReviewCheckDefinition(
            check_id=PLUGIN_VERIFY_CHECK_ID,
            label="Plugin verification",
            category="verification",
            required=True,
            blocking=True,
            waivable=False,
        ),
    )
)
