"""Send a review mark made on the canvas back to the EDITH engine.

The canvas writes `review_state` on the node itself (PUT /api/sketches/{id}/nodes/edit
with {"nodeProperties": {"review_state": "yes"}}); that is what the UI reads, and it
survives re-enrichment. This adds the engine side: the node's `primary_claim_id`
(the best-scored claim, the one behind its confidence) is confirmed with the same
state, and the engine's recomputed score and label are written back onto the node.

Only that one claim. A node can be the target of several claims from different
subjects (an account found by both an email and a username search); one "no" must
not rule out the others. `source_claim_ids` stays on the node as provenance.

Best effort: if the engine is down the mark on the canvas still stands, and the
failure is logged on the sketch.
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


def _prop(props: Any, name: str) -> Any:
    v = getattr(props, name, None)
    if v is None and isinstance(props, dict):
        v = props.get(name)
    return v


def primary_claim(props: Any) -> Optional[str]:
    """The claim a mark goes to: primary_claim_id, or the only claim if there's one."""
    cid = _prop(props, "primary_claim_id")
    if cid:
        return str(cid)
    ids = _prop(props, "source_claim_ids") or []
    return str(ids[0]) if len(ids) == 1 else None


def sync_review(
    sketch_id: str,
    node_id: str,
    state: str,
    graph_service: Any = None,
    confirm: Callable[[str, str], Dict[str, Any]] = _client.confirm_sync,
) -> List[Dict[str, Any]]:
    """Confirm the node's primary engine claim with `state`; write the new score back."""
    if graph_service is None:
        from flowsint_core.core.graph import create_graph_service

        graph_service = create_graph_service(sketch_id=sketch_id, enable_batching=False)
    nodes = graph_service.get_nodes_by_ids([node_id])
    if not nodes:
        return []
    cid = primary_claim(nodes[0].nodeProperties)
    if not cid:
        _logger.Logger.warn(
            sketch_id,
            {"message": "Mark saved on the canvas; no engine claim to send it to"},
        )
        return []
    try:
        result = confirm(cid, state)
    except Exception as exc:
        _logger.Logger.warn(
            sketch_id,
            {
                "message": f"EDITH engine didn't take the mark on claim {cid}: {type(exc).__name__}"
            },
        )
        return []
    if isinstance(result.get("score"), (int, float)):
        graph_service.update_node(
            element_id=node_id,
            updates={
                "nodeProperties": {
                    "confidence": float(result["score"]),
                    "confidence_label": result.get("label"),
                }
            },
        )
    return [result]
