import argparse
import json
from pathlib import Path
from typing import Any, Dict

from aegis_dispatch.graph import RoadNetwork
from aegis_dispatch.models import DemandRequest, HubStock, Node, RoadEdge
from aegis_dispatch.simulator import DisasterSimulator, DisruptionEvent


def load_scenario(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def build_network(raw: Dict[str, Any]) -> RoadNetwork:
    net = RoadNetwork()
    for item in raw["nodes"]:
        net.add_node(Node.model_validate(item))
    for item in raw["edges"]:
        net.add_edge(RoadEdge.model_validate(item))
    return net


def run_cli(scenario_path: Path, use_optimizer: bool = True) -> None:
    raw = load_scenario(scenario_path)
    net = build_network(raw)
    stocks = [HubStock.model_validate(s) for s in raw["stocks"]]
    requests = [DemandRequest.model_validate(r) for r in raw["requests"]]
    events = [DisruptionEvent.model_validate(e) for e in raw.get("events", [])]

    sim = DisasterSimulator(
        network=net,
        initial_stocks=stocks,
        initial_requests=requests,
        use_optimizer=use_optimizer,
    )
    snapshots = sim.run(events)

    mode_label = "MILP Optimizer" if use_optimizer else "Baseline Matcher"
    print(f"=== AegisDispatch Simulation ({mode_label}) ===")
    for snap in snapshots:
        m = snap.metrics
        print(
            f"v{snap.plan_version} | {snap.event_note} | "
            f"Fulfilled: {m['total_fulfilled']}/{m['total_requested']} "
            f"({m['fulfillment_pct']}%) | Unmet: {m['unmet_qty']} | "
            f"Avg ETA: {m['avg_travel_min']} min"
        )
        for alloc in snap.allocations:
            route_str = " -> ".join(alloc.route_path)
            print(
                f"   [{alloc.alloc_id}] {alloc.hub_node_id} -> {alloc.request_id} "
                f"({alloc.resource_type} x{alloc.qty}) via {route_str} ({alloc.travel_min}m)"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AegisDispatch scenario simulation")
    parser.add_argument(
        "--scenario",
        type=Path,
        default=Path("data/sample_scenario.json"),
        help="Path to scenario JSON file",
    )
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="Run baseline heuristic instead of MILP optimizer",
    )
    args = parser.parse_args()
    run_cli(args.scenario, use_optimizer=not args.baseline)


if __name__ == "__main__":
    main()