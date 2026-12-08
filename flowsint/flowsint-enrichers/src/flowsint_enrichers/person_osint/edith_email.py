from flowsint_enrichers.registry import flowsint_enricher
from flowsint_types import Email, PersonAccount

from ._engine import EdithEngineEnricher


@flowsint_enricher
class EdithEmailEnricher(EdithEngineEnricher):
    """[EDITH] Every public source the EDITH engine can run for a email."""

    InputType = Email
    OutputType = PersonAccount
    seed_kind = "email"
    seed_field = "email"
    category_name = "Email"

    @classmethod
    def name(cls) -> str:
        return "edith_email"


InputType = EdithEmailEnricher.InputType
OutputType = EdithEmailEnricher.OutputType
