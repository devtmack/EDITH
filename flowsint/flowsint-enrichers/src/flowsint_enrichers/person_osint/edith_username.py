from flowsint_enrichers.registry import flowsint_enricher
from flowsint_types import PersonAccount, Username

from ._engine import EdithEngineEnricher


@flowsint_enricher
class EdithUsernameEnricher(EdithEngineEnricher):
    """[EDITH] Every public source the EDITH engine can run for a username."""

    InputType = Username
    OutputType = PersonAccount
    seed_kind = "username"
    seed_field = "value"
    category_name = "social"

    @classmethod
    def name(cls) -> str:
        return "edith_username"


InputType = EdithUsernameEnricher.InputType
OutputType = EdithUsernameEnricher.OutputType
