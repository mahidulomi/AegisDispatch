import json
from pathlib import Path
from typing import Any, Dict, List

import folium
import streamlit as st
from streamlit_folium import st_folium

from aegis_dispatch.cli import build_network, load_scenario
from aegis_dispatch.models import DemandRequest, HubStock, NodeType
from aegis_dispatch.providers import RealTimeConditionProvider
from aegis_dispatch.simulator import DisasterSimulator, DisruptionEvent, EventType


def _build_map(
    raw: Dict[str, Any],
    blocked_edges: List[str],
    route_paths: List[List[str]],
) -> folium.Map:
    nodes_by_id: Dict[str, Dict[str, Any]] = {n["node_id"]: n for n in raw["nodes"]}
    first_node = raw["nodes"][0]
    m = folium.Map(
        location=[float(first_node["lat"]), float(first_node["lon"])],
        zoom_start=9,
        tiles="OpenStreetMap",
    )

    color_map = {
        NodeType.HUB.value: "green",
        NodeType.JUNCTION.value: "blue",
        NodeType.ZONE.value: "red",
    }

    for node in raw["nodes"]:
        ntype = node["node_type"]
        folium.CircleMarker(
            location=[float(node["lat"]), float(node["lon"])],
            radius=8,
            color=color_map.get(ntype, "gray"),
            fill=True,
            fill_opacity=0.85,
            popup=f"{node['node_id']} - {node['name']} ({ntype})",
            tooltip=f"{node['node_id']}: {node['name']}",
        ).add_to(m)

    for edge in raw["edges"]:
        u = nodes_by_id.get(edge["from_node"])
        v = nodes_by_id.get(edge["to_node"])
        if not u or not v:
            continue
        is_blk = edge["edge_id"] in blocked_edges or bool(edge.get("is_blocked", False))
        folium.PolyLine(
            locations=[[float(u["lat"]), float(u["lon"])], [float(v["lat"]), float(v["lon"])]],
            color="red" if is_blk else "#7f8c8d",
            weight=4 if is_blk else 2,
            dash_array="6, 6" if is_blk else None,
            tooltip=f"{edge['edge_id']}: {edge['distance_km']} km | hazard={edge.get('hazard_score', 0.0)}",
        ).add_to(m)

    palette = ["#0b5ed7", "#198754", "#6f42c1", "#fd7e14"]
    for idx, path in enumerate(route_paths):
        if len(path) < 2:
            continue
        coords = [
            [float(nodes_by_id[nid]["lat"]), float(nodes_by_id[nid]["lon"])]
            for nid in path
            if nid in nodes_by_id
        ]
        if len(coords) >= 2:
            folium.PolyLine(
                locations=coords,
                color=palette[idx % len(palette)],
                weight=5,
                opacity=0.9,
                tooltip=f"Active Route: {' -> '.join(path)}",
            ).add_to(m)

    return m


def main() -> None:
    st.set_page_config(page_title="AegisDispatch Control Tower", layout="wide")
    st.title("AegisDispatch — Disaster Resource & Route Control Tower")

    scenario_file = st.sidebar.text_input("Scenario JSON Path", value="data/sample_scenario.json")
    solver_mode = st.sidebar.radio("Solver Engine", ["MILP Optimizer", "Baseline Matcher"])
    live_url = st.sidebar.text_input("Live Traffic/Hazard URL (Optional)", value="")

    st.sidebar.markdown("### Live Disruption Trigger")
    extra_block_edge = st.sidebar.text_input("Block Edge ID on Step 3 (e.g. E4)", value="")
    extra_req_id = st.sidebar.text_input("New SOS Request ID", value="REQ-LIVE-1")
    extra_req_zone = st.sidebar.text_input("New SOS Zone Node", value="Z1")
    extra_req_qty = st.sidebar.number_input("New SOS Qty", min_value=0, max_value=500, value=0)
    extra_req_urgency = st.sidebar.slider("New SOS Urgency", min_value=1, max_value=10, value=10)

    path = Path(scenario_file)
    if not path.exists():
        st.error(f"Scenario file not found: {scenario_file}")
        return

    raw = load_scenario(path)
    net = build_network(raw)

    provider = RealTimeConditionProvider()
    rt_status = provider.apply_to_network(net, live_url=live_url.strip() or None)
    st.caption(
        f"Condition Source: **{rt_status['source']}** | Edges Updated: **{rt_status['edges_updated']}**"
    )

    stocks = [HubStock.model_validate(s) for s in raw["stocks"]]
    requests = [DemandRequest.model_validate(r) for r in raw["requests"]]
    events = [DisruptionEvent.model_validate(e) for e in raw.get("events", [])]

    max_step = max([e.step for e in events], default=0) + 1
    if extra_block_edge.strip():
        events.append(
            DisruptionEvent(
                step=max_step,
                event_type=EventType.ROAD_BLOCK,
                edge_id=extra_block_edge.strip(),
                note=f"Live operator blocked {extra_block_edge.strip()}",
            )
        )
        max_step += 1

    if extra_req_qty > 0 and extra_req_id.strip() and extra_req_zone.strip():
        events.append(
            DisruptionEvent(
                step=max_step,
                event_type=EventType.NEW_REQUEST,
                note=f"Live SOS {extra_req_id.strip()} at {extra_req_zone.strip()}",
                new_request=DemandRequest(
                    request_id=extra_req_id.strip(),
                    zone_node_id=extra_req_zone.strip(),
                    idempotency_key=f"KEY-{extra_req_id.strip()}",
                    resource_type="water",
                    requested_qty=int(extra_req_qty),
                    urgency=int(extra_req_urgency),
                ),
            )
        )

    sim = DisasterSimulator(
        network=net,
        initial_stocks=stocks,
        initial_requests=requests,
        use_optimizer=(solver_mode == "MILP Optimizer"),
    )
    snapshots = sim.run(events)

    step_idx = st.slider(
        "Simulation Plan Version",
        min_value=1,
        max_value=len(snapshots),
        value=len(snapshots),
    )
    snap = snapshots[step_idx - 1]
    m = snap.metrics

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Fulfillment Rate", f"{m['fulfillment_pct']}%")
    c2.metric("Fulfilled Units", f"{m['total_fulfilled']} / {m['total_requested']}")
    c3.metric("Unmet Demand", str(m["unmet_qty"]))
    c4.metric("Weighted Avg ETA", f"{m['avg_travel_min']} min")

    st.info(f"**Plan v{snap.plan_version}:** {snap.event_note}")

    blocked_now = [eid for eid, edge in net.edges.items() if edge.is_blocked]
    active_routes = [a.route_path for a in snap.allocations if a.route_path]

    left_col, right_col = st.columns([3, 2])
    with left_col:
        st.subheader("Network & Active Dispatch Routes")
        folium_map = _build_map(raw, blocked_edges=blocked_now, route_paths=active_routes)
        st_folium(folium_map, width=720, height=440)

    with right_col:
        st.subheader("Allocation Lines")
        if snap.allocations:
            st.dataframe(
                [
                    {
                        "Alloc": a.alloc_id,
                        "Hub": a.hub_node_id,
                        "Req": a.request_id,
                        "Resource": a.resource_type,
                        "Qty": a.qty,
                        "ETA (m)": a.travel_min,
                        "Route": " -> ".join(a.route_path),
                    }
                    for a in snap.allocations
                ],
                use_container_width=True,
            )
        else:
            st.write("No new allocation lines generated in this step.")

        st.subheader("Request Status")
        st.dataframe(
            [
                {
                    "Req ID": r.request_id,
                    "Zone": r.zone_node_id,
                    "Res": r.resource_type,
                    "Urg": r.urgency,
                    "Done/Req": f"{r.fulfilled_qty}/{r.requested_qty}",
                    "Status": r.status.value
                }
                for r in snap.requests
            ],
            width="stretch",
        )


if __name__ == "__main__":
    main()