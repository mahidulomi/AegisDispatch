from typing import Dict, List, Tuple
import numpy as np
from scipy.optimize import LinearConstraint, milp

from aegis_dispatch.graph import RoadNetwork
from aegis_dispatch.models import (
    AllocationLine,
    DemandRequest,
    HubStock,
    RequestStatus,
)


def _refresh_request_status(req: DemandRequest) -> None:
    if req.fulfilled_qty <= 0:
        req.status = RequestStatus.PENDING
    elif req.fulfilled_qty >= req.requested_qty:
        req.fulfilled_qty = req.requested_qty
        req.status = RequestStatus.FULFILLED
    else:
        req.status = RequestStatus.PARTIAL


def solve_baseline(
    network: RoadNetwork,
    stocks: List[HubStock],
    requests: List[DemandRequest],
    plan_version: int = 1,
    cost_weight: float = 0.05,
) -> Tuple[List[AllocationLine], List[HubStock], List[DemandRequest]]:
    stock_map: Dict[Tuple[str, str], HubStock] = {
        (s.hub_node_id, s.resource_type): s.model_copy(deep=True) for s in stocks
    }
    updated_requests: List[DemandRequest] = [r.model_copy(deep=True) for r in requests]
    allocations: List[AllocationLine] = []

    ordered_requests = sorted(
        updated_requests, key=lambda r: (-r.urgency, r.request_id)
    )
    alloc_counter = 1

    for req in ordered_requests:
        remaining = req.requested_qty - req.fulfilled_qty
        if remaining <= 0:
            _refresh_request_status(req)
            continue

        candidate_hubs: List[Tuple[float, str, List[str], float]] = []
        for (hub_id, res_type), stock in stock_map.items():
            if res_type != req.resource_type or stock.available_qty <= 0:
                continue
            route_info = network.shortest_path(hub_id, req.zone_node_id)
            if route_info is None:
                continue
            path, travel_min, eff_cost = route_info
            candidate_hubs.append((eff_cost, hub_id, path, travel_min))

        candidate_hubs.sort(key=lambda item: item[0])

        for eff_cost, hub_id, path, travel_min in candidate_hubs:
            if remaining <= 0:
                break
            stock = stock_map[(hub_id, req.resource_type)]
            send_qty = min(remaining, stock.available_qty)
            if send_qty <= 0:
                continue

            stock.available_qty -= send_qty
            req.fulfilled_qty += send_qty
            remaining -= send_qty

            allocations.append(
                AllocationLine(
                    alloc_id=f"A{plan_version}-{alloc_counter:03d}",
                    plan_version=plan_version,
                    request_id=req.request_id,
                    hub_node_id=hub_id,
                    resource_type=req.resource_type,
                    qty=send_qty,
                    travel_min=travel_min,
                    route_path=path,
                    reason=(
                        f"Baseline urgency={req.urgency} via "
                        f"{'->'.join(path)} (cost={round(eff_cost * send_qty * cost_weight, 2)})"
                    ),
                )
            )
            alloc_counter += 1

        _refresh_request_status(req)

    return allocations, list(stock_map.values()), updated_requests


def solve_optimized(
    network: RoadNetwork,
    stocks: List[HubStock],
    requests: List[DemandRequest],
    plan_version: int = 1,
    cost_weight: float = 0.05,
) -> Tuple[List[AllocationLine], List[HubStock], List[DemandRequest]]:
    stock_map: Dict[Tuple[str, str], HubStock] = {
        (s.hub_node_id, s.resource_type): s.model_copy(deep=True) for s in stocks
    }
    updated_requests: List[DemandRequest] = [r.model_copy(deep=True) for r in requests]
    allocations: List[AllocationLine] = []

    feasible_pairs: List[Tuple[int, int, str, List[str], float, float]] = []
    for r_idx, req in enumerate(updated_requests):
        remaining = req.requested_qty - req.fulfilled_qty
        if remaining <= 0:
            continue
        for (hub_id, res_type), stock in stock_map.items():
            if res_type != req.resource_type or stock.available_qty <= 0:
                continue
            route_info = network.shortest_path(hub_id, req.zone_node_id)
            if route_info is None:
                continue
            path, travel_min, eff_cost = route_info
            unit_reward = (req.urgency * 10.0) - (eff_cost * cost_weight)
            feasible_pairs.append((r_idx, remaining, hub_id, path, travel_min, unit_reward))

    if not feasible_pairs:
        for req in updated_requests:
            _refresh_request_status(req)
        return allocations, list(stock_map.values()), updated_requests

    n_vars = len(feasible_pairs)
    c = np.array([-item[5] for item in feasible_pairs], dtype=float)
    integrality = np.ones(n_vars, dtype=int)
    bounds = (np.zeros(n_vars, dtype=float), np.inf * np.ones(n_vars, dtype=float))

    rows: List[List[float]] = []
    lb: List[float] = []
    ub: List[float] = []

    active_req_indices = sorted({item[0] for item in feasible_pairs})
    for r_idx in active_req_indices:
        rem_cap = float(feasible_pairs[[i for i, it in enumerate(feasible_pairs) if it[0] == r_idx][0]][1])
        row = [1.0 if item[0] == r_idx else 0.0 for item in feasible_pairs]
        rows.append(row)
        lb.append(-np.inf)
        ub.append(rem_cap)

    active_stock_keys = sorted(
        {(item[2], updated_requests[item[0]].resource_type) for item in feasible_pairs}
    )
    for hub_id, res_type in active_stock_keys:
        avail_cap = float(stock_map[(hub_id, res_type)].available_qty)
        row = [
            1.0
            if (
                item[2] == hub_id
                and updated_requests[item[0]].resource_type == res_type
            )
            else 0.0
            for item in feasible_pairs
        ]
        rows.append(row)
        lb.append(-np.inf)
        ub.append(avail_cap)

    constraints = LinearConstraint(np.array(rows, dtype=float), lb, ub)
    res = milp(c=c, integrality=integrality, bounds=bounds, constraints=constraints)

    alloc_counter = 1
    if res.success and res.x is not None:
        for var_idx, raw_qty in enumerate(res.x):
            send_qty = int(round(float(raw_qty)))
            if send_qty <= 0:
                continue
            r_idx, _, hub_id, path, travel_min, unit_reward = feasible_pairs[var_idx]
            req = updated_requests[r_idx]
            stock = stock_map[(hub_id, req.resource_type)]

            send_qty = min(send_qty, stock.available_qty, req.requested_qty - req.fulfilled_qty)
            if send_qty <= 0:
                continue

            stock.available_qty -= send_qty
            req.fulfilled_qty += send_qty

            allocations.append(
                AllocationLine(
                    alloc_id=f"A{plan_version}-{alloc_counter:03d}",
                    plan_version=plan_version,
                    request_id=req.request_id,
                    hub_node_id=hub_id,
                    resource_type=req.resource_type,
                    qty=send_qty,
                    travel_min=travel_min,
                    route_path=path,
                    reason=(
                        f"MILP urgency={req.urgency} net_score={round(unit_reward, 2)} "
                        f"via {'->'.join(path)}"
                    ),
                )
            )
            alloc_counter += 1

    for req in updated_requests:
        _refresh_request_status(req)

    return allocations, list(stock_map.values()), updated_requests