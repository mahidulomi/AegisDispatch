from typing import Dict, List, Optional, Tuple
import networkx as nx

from aegis_dispatch.models import Node, RoadEdge


class RoadNetwork:
    def __init__(self, hazard_weight: float = 25.0) -> None:
        self.hazard_weight = hazard_weight
        self.graph: nx.DiGraph = nx.DiGraph()
        self.nodes: Dict[str, Node] = {}
        self.edges: Dict[str, RoadEdge] = {}

    def add_node(self, node: Node) -> None:
        self.nodes[node.node_id] = node
        self.graph.add_node(
            node.node_id,
            name=node.name,
            node_type=node.node_type.value,
            lat=node.lat,
            lon=node.lon,
        )

    def add_edge(self, edge: RoadEdge) -> None:
        if edge.from_node not in self.nodes or edge.to_node not in self.nodes:
            raise ValueError(f"Missing endpoint node for edge '{edge.edge_id}'")
        self.edges[edge.edge_id] = edge
        self._sync_edge_weight(edge)

    def _compute_travel_min(self, edge: RoadEdge) -> float:
        return (edge.distance_km / edge.speed_kmh) * 60.0

    def _compute_effective_cost(self, edge: RoadEdge) -> float:
        travel_min = self._compute_travel_min(edge)
        return travel_min * (1.0 + self.hazard_weight * edge.hazard_score)

    def _sync_edge_weight(self, edge: RoadEdge) -> None:
        travel_min = self._compute_travel_min(edge)
        effective_cost = self._compute_effective_cost(edge)
        if edge.is_blocked or edge.capacity <= 0:
            if self.graph.has_edge(edge.from_node, edge.to_node):
                self.graph.remove_edge(edge.from_node, edge.to_node)
            return

        self.graph.add_edge(
            edge.from_node,
            edge.to_node,
            edge_id=edge.edge_id,
            weight=effective_cost,
            travel_min=travel_min,
            hazard_score=edge.hazard_score,
            capacity=edge.capacity,
        )

    def block_edge(self, edge_id: str, blocked: bool = True) -> None:
        edge = self._get_edge(edge_id)
        edge.is_blocked = blocked
        self._sync_edge_weight(edge)

    def update_edge_realtime(
        self,
        edge_id: str,
        speed_kmh: Optional[float] = None,
        hazard_score: Optional[float] = None,
        is_blocked: Optional[bool] = None,
    ) -> None:
        edge = self._get_edge(edge_id)
        if speed_kmh is not None:
            if speed_kmh <= 0.0:
                raise ValueError("speed_kmh must be greater than 0")
            edge.speed_kmh = speed_kmh
        if hazard_score is not None:
            if not (0.0 <= hazard_score <= 1.0):
                raise ValueError("hazard_score must be between 0.0 and 1.0")
            edge.hazard_score = hazard_score
        if is_blocked is not None:
            edge.is_blocked = is_blocked
        self._sync_edge_weight(edge)

    def _get_edge(self, edge_id: str) -> RoadEdge:
        if edge_id not in self.edges:
            raise KeyError(f"Unknown edge_id '{edge_id}'")
        return self.edges[edge_id]

    def shortest_path(
        self, source_node_id: str, target_node_id: str
    ) -> Optional[Tuple[List[str], float, float]]:
        if source_node_id not in self.graph or target_node_id not in self.graph:
            return None
        try:
            path: List[str] = nx.shortest_path(
                self.graph,
                source=source_node_id,
                target=target_node_id,
                weight="weight",
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

        total_travel_min = 0.0
        total_cost = 0.0
        for u, v in zip(path[:-1], path[1:]):
            edge_data = self.graph[u][v]
            total_travel_min += float(edge_data["travel_min"])
            total_cost += float(edge_data["weight"])

        return path, round(total_travel_min, 2), round(total_cost, 2)