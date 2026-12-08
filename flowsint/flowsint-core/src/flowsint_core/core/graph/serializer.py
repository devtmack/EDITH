"""
Graph property serialization utilities.

This module provides utilities for serializing complex Python objects
into Neo4j-compatible primitive types, following the Single Responsibility Principle.
"""

import logging
from typing import Any, Callable, Dict, List, Optional, Type, Union

from pydantic import BaseModel, ValidationError

from flowsint_core.utils import flatten, unflatten
from flowsint_types import FlowsintType

from .types import GraphEdge, GraphNode, NodeMetadata

# Callable that resolves a type name to a FlowsintType subclass (or None).
TypeResolver = Callable[[str], Optional[Type[FlowsintType]]]

log = logging.getLogger(__name__)


def node_key(obj: Any) -> Optional[str]:
    """EDITH patch: the merge key of a node or entity, nodeKey or else nodeLabel."""
    return getattr(obj, "nodeKey", None) or getattr(obj, "nodeLabel", None)


class GraphSerializer:
    """
    Handles serialization of complex objects to Neo4j-compatible types.

    This class is responsible for converting Pydantic models, nested objects,
    and other complex types into primitive types that can be stored in Neo4j.
    """

    @staticmethod
    def _clean_empty_values(data: Dict[str, Any]) -> Dict[str, Any]:
        """Remove empty string values from dict to avoid Pydantic validation errors."""
        cleaned: Dict[str, Any] = {}
        for key, value in data.items():
            if value == "" or value is None:
                continue
            if isinstance(value, dict):
                cleaned_nested = GraphSerializer._clean_empty_values(value)
                if cleaned_nested:
                    cleaned[key] = cleaned_nested
            elif isinstance(value, list):
                cleaned_list = [
                    (
                        GraphSerializer._clean_empty_values(item)
                        if isinstance(item, dict)
                        else item
                    )
                    for item in value
                    if item != "" and item is not None
                ]
                if cleaned_list:
                    cleaned[key] = cleaned_list
            else:
                cleaned[key] = value
        return cleaned

    @staticmethod
    def flatten(dict: Dict[str, Any]) -> Dict[str, Any]:
        return flatten(dict, remove_empty=False)

    @staticmethod
    def parse_flowsint_type(
        entity: Dict,
        nodeType: str,
        type_resolver: Optional[TypeResolver] = None,
    ) -> FlowsintType:
        if not type_resolver:
            from flowsint_core.core.services.type_registry_service import (
                local_type_resolver,
            )

            type_resolver = local_type_resolver
        DetectedType = type_resolver(nodeType)
        if not DetectedType:
            raise ValueError(f"Unknown type: {nodeType}")
        properties = GraphSerializer._clean_empty_values(entity)
        try:
            return DetectedType(**properties)
        except ValidationError as e:
            # if fields fail let's still return the object with problematic fields filtered
            invalid_fields = {err["loc"][0] for err in e.errors()}
            cleaned_props = {
                k: v for k, v in properties.items() if k not in invalid_fields
            }
            try:
                return DetectedType(**cleaned_props)
            except ValidationError as e2:
                # EDITH patch: a node missing a required field (a free-text
                # Location with no city or ZIP, say) is shown as stored rather
                # than failing the whole sketch. Logged so schema drift is seen.
                log.warning(
                    "%s node doesn't fit its type (%s); shown as stored",
                    nodeType,
                    ", ".join(
                        sorted(
                            {str(err["loc"][0]) for err in e2.errors() if err["loc"]}
                        )
                    )
                    or "unknown field",
                )
                return DetectedType.model_construct(**properties)

    @staticmethod
    def graph_node_to_flowsint_type(node: GraphNode) -> FlowsintType:
        return node.nodeProperties

    @staticmethod
    def neo4j_dict_to_graph_node(
        node_dict: Dict[str, Any],
        type_resolver: Optional[TypeResolver] = None,
    ) -> GraphNode:
        """Convert a flattened Neo4j node record to a GraphNode instance.

        Unflattens the data, parses the nodeProperties into the appropriate
        FlowsintType subclass, and constructs a complete GraphNode.
        """
        data = node_dict.get("data")
        node_id = str(node_dict.get("id"))
        if not data:
            raise Exception("Could not find node data to extract.")
        # unflatten object from neo4j
        node_dict = unflatten(data)
        node_type = node_dict.get(
            "nodeType", node_dict.get("type", "")
        )  # legacy support type
        nodeLabel = str(node_dict.get("nodeLabel", node_dict.get("label", "")))
        nodeKey = node_dict.get("nodeKey")  # EDITH patch
        node_properties = node_dict.get("nodeProperties", {})
        node_metadata = node_dict.get("nodeMetadata", {})

        node_properties.pop(
            "nodeLabel", None
        )  # remove nodeLabel from original pydantic

        entity = GraphSerializer.parse_flowsint_type(
            node_properties, node_type, type_resolver=type_resolver
        )
        return GraphNode(
            id=node_id,
            nodeLabel=nodeLabel,
            nodeKey=str(nodeKey) if nodeKey else None,
            nodeType=node_type,
            nodeColor=node_dict.get("nodeColor"),
            nodeSize=node_dict.get("nodeSize"),
            nodeImage=node_dict.get("nodeImage"),
            nodeIcon=node_dict.get("nodeIcon"),
            nodeFlag=node_dict.get("nodeFlag"),
            nodeShape=node_dict.get("nodeShape"),
            x=node_dict.get("x"),
            y=node_dict.get("y"),
            nodeProperties=entity,
            nodeMetadata=node_metadata,
        )

    @staticmethod
    def flowsint_type_to_neo4j_dict(entity: FlowsintType) -> Dict[str, Any]:
        node_type = entity.__class__.__name__.lower()
        node_label = entity.nodeLabel
        node_shape = (
            "square" if node_type in ["document", "image", "bankaccount"] else "circle"
        )
        graph_node = GraphNode(
            id="",
            nodeColor=None,
            nodeIcon=None,
            nodeImage=None,
            nodeFlag=None,
            nodeShape=node_shape,
            nodeLabel=node_label or "",
            nodeKey=node_key(entity) or "",  # EDITH patch
            nodeType=node_type,
            nodeProperties=entity,
            nodeMetadata=NodeMetadata(),
        )
        return GraphSerializer.graph_node_to_neo4j_dict(graph_node)

    @staticmethod
    def graph_node_to_neo4j_dict(node: GraphNode) -> Dict[str, Any]:
        """Convert a GraphNode to a flattened Neo4j-compatible dict.

        Serializes the model to JSON-compatible types and flattens nested
        structures into dot-notation keys for Neo4j property storage.

        nodeProperties uses exclude_unset: repository._build_node_query does
        `SET n += $props`, so a full dump of a partial FlowsintType would
        null out fields a prior enricher already set on the same node.
        """
        neo4j_dict = node.model_dump(
            mode="json", serialize_as_any=True, exclude={"nodeProperties"}
        )
        node_properties = node.nodeProperties
        neo4j_dict["nodeProperties"] = (
            node_properties.model_dump(mode="json", exclude_unset=True)
            if isinstance(node_properties, BaseModel)
            else node_properties
        )
        # EDITH patch: always store the merge key, defaulting to the label.
        neo4j_dict["nodeKey"] = node_key(node) or ""
        neo4j_dict_flatten = flatten(neo4j_dict, remove_empty=False)
        neo4j_dict_flatten.pop(
            "nodeProperties.nodeLabel", None
        )  # remove nodeLabel from original pydantic
        return neo4j_dict_flatten

    @staticmethod
    def neo4j_dict_to_graph_edge(edge_dict: Dict[str, Any]) -> GraphEdge:
        """Convert a Neo4j relationship record to a GraphEdge instance."""
        return GraphEdge(
            id=str(edge_dict.get("id")),
            source=str(edge_dict.get("source")),
            target=str(edge_dict.get("target")),
            label=str(edge_dict.get("type")),
        )

    @staticmethod
    def graph_edge_to_neo4j_dict(
        from_obj: Union[FlowsintType, GraphNode],
        to_obj: Union[FlowsintType, GraphNode],
        label: str,
    ) -> Dict[str, Any]:
        """Build a Neo4j relationship dict for matching nodes by type and key.

        Creates a relationship descriptor that identifies source and target nodes
        by their nodeType and nodeKey (EDITH patch: nodeKey, or nodeLabel when a type
        sets none), allowing relationship creation without IDs.
        """
        from_type = (
            from_obj.__class__.__name__.lower()
            if isinstance(from_obj, FlowsintType)
            else from_obj.nodeType
        )
        to_type = (
            to_obj.__class__.__name__.lower()
            if isinstance(to_obj, FlowsintType)
            else to_obj.nodeType
        )
        return {
            "from_type": from_type,
            "from_label": node_key(from_obj),
            "to_type": to_type,
            "to_label": node_key(to_obj),
            "rel_label": label,
        }

    @staticmethod
    def deserialize_nodes(
        node_dicts: List[Dict[str, Any]],
        type_resolver: Optional[TypeResolver] = None,
    ) -> List[GraphNode]:
        """Convert a list of Neo4j node records to GraphNode instances."""
        return [
            GraphSerializer.neo4j_dict_to_graph_node(
                node_dict, type_resolver=type_resolver
            )
            for node_dict in node_dicts
        ]

    @staticmethod
    def serialize_nodes(nodes: List[GraphNode]) -> List[Dict[str, Any]]:
        """Convert a list of Neo4j node records to GraphNode instances."""
        return [GraphSerializer.graph_node_to_neo4j_dict(node) for node in nodes]

    @staticmethod
    def serialize_flowsint_types(nodes: List[FlowsintType]) -> List[Dict[str, Any]]:
        """Convert a list of Neo4j node records to GraphNode instances."""
        return [GraphSerializer.flowsint_type_to_neo4j_dict(node) for node in nodes]

    @staticmethod
    def deserialize_edges(edge_dicts: List[Dict[str, Any]]) -> List[GraphEdge]:
        """Convert a list of Neo4j relationship records to GraphEdge instances."""
        return [
            GraphSerializer.neo4j_dict_to_graph_edge(edge_dict)
            for edge_dict in edge_dicts
        ]
