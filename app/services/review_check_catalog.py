from __future__ import annotations

from dataclasses import dataclass

from app.models.review_check import RUFF_CHECK_ID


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

    Registering another check requires adding its runner dispatch first; the
    production catalog currently exposes only the Ruff runner.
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
            raise ValueError(f"未知的审核检查：{normalized}")
        return definition


review_check_catalog = ReviewCheckCatalog(
    (
        ReviewCheckDefinition(
            check_id=RUFF_CHECK_ID,
            label="Python / Ruff",
            category="quality",
            required=True,
            blocking=True,
            waivable=True,
        ),
    )
)
