from aegis_dispatch.graph import RoadNetwork
from aegis_dispatch.models import DemandRequest, HubStock, Node, NodeType, RoadEdge
from aegis_dispatch.simulator import DisasterSimulator, DisruptionEvent, EventType


def _sample_net() -> RoadNetwork:
    g = RoadNetwork()
    g.add_node(Node(node_id="H1", name="Hub 1", node_type=NodeType.HUB, lat=23.75, lon=90.39))
    g.add_node(Node(node_id="J1", name="Junc 1", node_type=NodeType.JUNCTION, lat=23.76, lon=90.40))
    g.add_node(Node(node_id="Z1", name="Zone 1", node_type=NodeType.ZONE, lat=23.77, lon=90.41))
    g.add_edge(RoadEdge(edge_id="E1", from_node="H1", to_node="Z1", distance_km=5.0, speed_kmh=30.0))
    g.add_edge(RoadEdge(edge_id="E2", from_node="H1", to_node="J1", distance_km=4.0, speed_kmh=30.0))
    g.add_edge(RoadEdge(edge_id="E3", from_node="J1", to_node="Z1", distance_km=5.0, speed_kmh=30.0))
    return g


def test_reroute_on_road_block() -> None:
    g = _sample_net()
    stocks = [HubStock(hub_node_id="H1", resource_type="water", available_qty=100)]
    reqs = [
        DemandRequest(
            request_id="R1",
            zone_node_id="Z1",
            idempotency_key="IDEM-1",
            resource_type="water",
            requested_qty=50,
            urgency=8,
        )
    ]
    events = [
        DisruptionEvent(step=1, event_type=EventType.ROAD_BLOCK, edge_id="E1", note="Block E1")
    ]
    sim = DisasterSimulator(g, stocks, reqs, use_optimizer=True)
    snaps = sim.run(events)

    assert len(snaps) == 2
    assert snaps[0].allocations[0].route_path == ["H1", "Z1"]
    assert snaps[-1].metrics["total_fulfilled"] == 50

    reroute = g.shortest_path("H1", "Z1")
    assert reroute is not None
    assert reroute[0] == ["H1", "J1", "Z1"]


def test_idempotency_skips_duplicate_request() -> None:
    g = _sample_net()
    stocks = [HubStock(hub_node_id="H1", resource_type="water", available_qty=200)]
    reqs = [
        DemandRequest(
            request_id="R1",
            zone_node_id="Z1",
            idempotency_key="DUP-KEY",
            resource_type="water",
            requested_qty=40,
            urgency=7,
        )
    ]
    dup_req = DemandRequest(
        request_id="R1-DUP",
        zone_node_id="Z1",
        idempotency_key="DUP-KEY",
        resource_type="water",
        requested_qty=40,
        urgency=7,
    )
    events = [
        DisruptionEvent(step=1, event_type=EventType.NEW_REQUEST, new_request=dup_req)
    ]
    sim = DisasterSimulator(g, stocks, reqs, use_optimizer=True)
    snaps = sim.run(events)
    assert snaps[-1].metrics["total_requested"] == 40