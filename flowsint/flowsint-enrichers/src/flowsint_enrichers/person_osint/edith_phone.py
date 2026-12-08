from flowsint_enrichers.registry import flowsint_enricher
from flowsint_types import PersonAccount, Phone

from ._engine import EdithEngineEnricher


@flowsint_enricher
class EdithPhoneEnricher(EdithEngineEnricher):
    """[EDITH] Every public source the EDITH engine can run for a phone."""

    InputType = Phone
    OutputType = PersonAccount
    seed_kind = "phone"
    seed_field = "number"
    category_name = "phones"

    @classmethod
    def name(cls) -> str:
        return "edith_phone"


InputType = EdithPhoneEnricher.InputType
OutputType = EdithPhoneEnricher.OutputType
