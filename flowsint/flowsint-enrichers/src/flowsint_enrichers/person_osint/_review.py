"""Send a review mark made on the canvas back to the EDITH engine.

The canvas writes `review_state` on the node itself (PUT /api/sketches/{id}/nodes/edit
with {"nodeProperties": {"review_state": "yes"}}); that is what the UI reads, and it
survives re-enrichment. This adds the engine side: every claim id the node came from
(`source_claim_ids`) is confirmed with the same state, and the engine's recomputed
score and label are written back onto the node. Best effort: if the engine is down
the mark on the canvas still stands, and the failure is logged on the sketch.
"""

from typing import Any, Callable, Dict, List, Optional

from flowsint_core.core import logger as _logger

from . import _client

STATES = ("unset", "yes", "no", "maybe")


def review_state_in(updates: Any) -> Optional[str]:
    """The review_state a node edit sets, if any. Raises ValueError for a bad one."""
    if not isinstance(updates, dict):
        return None
    props = updates.get("nodeProperties")
    state = (
        props.get("review_state")
        if isinstance(props, dict)
        else updates.get("nodeProperties.review_state")
    )
    if state is None:
        return None
    if state not in STATES:
        raise ValueError(f"review_state must be one of {', '.join(STATES)}")
    return state


def sync_review(
    sketch_id: str,
    node_id: str,
    state: str,
    graph_service: Any = None,
    confirm: Callable[[str, str], Dict[str, Any]] = _client.confirm_sync,
) -> List[Dict[str, Any]]:
    """Confirm the node's engine claims with `state`; write the new score back."""
    if graph_service is None:
        from flowsint_core.core.graph import create_graph_service

        graph_service = create_graph_service(sketch_id=sketch_id, enable_batching=False)
    nodes = graph_service.get_nodes_by_ids([node_id])
    if not nodes:
        return []
    props = nodes[0].nodeProperties
    claim_ids = getattr(props, "source_claim_ids", None)
    if claim_ids is None and isinstance(props, dict):
        claim_ids = props.get("source_claim_ids")
    results = []
    for cid in claim_ids or []:
        try:
            results.append(confirm(str(cid), state))
        except Exception as exc:
            _logger.Logger.warn(
                sketch_id,
                {
                    "message": f"EDITH engine didn't take the mark on claim {cid}: {type(exc).__name__}"
                },
            )
    scored = [r for r in results if isinstance(r.get("score"), (int, float))]
    if scored:
        best = max(scored, key=lambda r: r["score"])
        graph_service.update_node(
            element_id=node_id,
            updates={
                "nodeProperties": {
                    "confidence": float(best["score"]),
                    "confidence_label": best.get("label"),
                }
            },
        )
    return results
