from flowsint_enrichers.registry import flowsint_enricher
from flowsint_types import Individual, PersonAccount

from ._engine import EdithEngineEnricher


@flowsint_enricher
class EdithNameEnricher(EdithEngineEnricher):
    """[EDITH] Every public source the EDITH engine can run for a name."""

    InputType = Individual
    OutputType = PersonAccount
    seed_kind = "name"
    seed_field = "full_name"
    category_name = "Individual"

    @classmethod
    def name(cls) -> str:
        return "edith_name"


InputType = EdithNameEnricher.InputType
OutputType = EdithNameEnricher.OutputType
