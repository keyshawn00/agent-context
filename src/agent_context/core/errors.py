class DuplicateEdgeError(ValueError):
    """Raised when an identical edge already exists in a Run."""

    def __init__(self, source_node_id: str, target_node_id: str, edge_type: str):
        self.source_node_id = source_node_id
        self.target_node_id = target_node_id
        self.edge_type = edge_type
        super().__init__(
            f"Edge already exists: {source_node_id} -> {target_node_id} ({edge_type})"
        )


class DuplicatePredecessorError(ValueError):
    """Raised when the same predecessor is declared more than once for a Node."""

    def __init__(self, predecessor_node_id: str):
        self.predecessor_node_id = predecessor_node_id
        super().__init__(f"Duplicate predecessor node ID: {predecessor_node_id}")
