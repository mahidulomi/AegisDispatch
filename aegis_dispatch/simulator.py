from enum import Enum
from typing import Any, Dict, List, Optional, Set
from pydantic import BaseModel, Field

from aegis_dispatch.graph import RoadNetwork
from aegis_dispatch.models import AllocationLine, DemandRequest, HubStock
from aegis_dispatch.solver import solve_baseline, solve_optimized


class EventType(str, Enum):
    ROAD_BLOCK = "ROAD_BLOCK"
    ROAD_UNBLOCK = "ROAD_UNBLOCK"
    HAZARD_SPIKE = "HAZARD_SPIKE"
    NEW_REQUEST = "NEW_REQUEST"
    STOCK_UPDATE = "STOCK_UPDATE"


class DisruptionEvent(BaseModel):
    step: int = Field(..., ge=1)
    event_type: EventType
    edge_id: Optional[str] = None
    speed_kmh: Optional[float] = None
    hazard_score: Optional[float] = None
    hub_node_id: Optional[str] = None
    resource_type: Optional[str] = None
    delta_qty: Optional[int] = None
    new_request: Optional[DemandRequest] = None
    note: str = ""


class StepSnapshot(BaseModel):
    plan_version: int
    event_note: str
    allocations: List[AllocationLine]
    stocks: List[HubStock]
    requests: List[DemandRequest]
    metrics: Dict[str, Any]


class DisasterSimulator:
    def __init__(
        self,
        network: RoadNetwork,
        initial_stocks: List[HubStock],
        initial_requests: List[DemandRequest],
        use_optimizer: bool = True,
    ) -> None:
        self.network = network
        self.stocks: List[HubStock] = [s.model_copy(deep=True) for s in initial_stocks]
        self.requests: List[DemandRequest] = [r.model_copy(deep=True) for r in initial_requests]
        self.use_optimizer = use_optimizer
        self.seen_idempotency_keys: Set[str] = {r.idempotency_key for r in self.requests}
        self.history: List[StepSnapshot] = []
        self.version: int = 0

    def _compute_metrics(
        self, allocations: List[AllocationLine], reqs: List[DemandRequest]
    ) -> Dict[str, Any]:
        total_requested = sum(r.requested_qty for r in reqs)
        total_fulfilled = sum(r.fulfilled_qty for r in reqs)
        unmet_qty = max(0, total_requested - total_fulfilled)
        critical_unmet = sum(
            max(0, r.requested_qty - r.fulfilled_qty)
            for r in reqs
            if r.urgency >= 8
        )
        total_units_sent = sum(a.qty for a in allocations)
        weighted_travel = sum(a.travel_min * a.qty for a in allocations)
        avg_travel_min = (
            round(weighted_travel / total_units_sent, 2) if total_units_sent > 0 else 0.0
        )
        fulfillment_pct = (
            round((total_fulfilled / total_requested) * 100.0, 2)
            if total_requested > 0
            else 100.0
        )
        return {
            "total_requested": total_requested,
            "total_fulfilled": total_fulfilled,
            "unmet_qty": unmet_qty,
            "critical_unmet": critical_unmet,
            "fulfillment_pct": fulfillment_pct,
            "avg_travel_min": avg_travel_min,
            "allocation_count": len(allocations),
        }

    def _run_solver_step(self, note: str) -> StepSnapshot:
        self.version += 1
        solver_fn = solve_optimized if self.use_optimizer else solve_baseline
        allocs, next_stocks, next_reqs = solver_fn(
            network=self.network,
            stocks=self.stocks,
            requests=self.requests,
            plan_version=self.version,
        )
        self.stocks = next_stocks
        self.requests = next_reqs
        snap = StepSnapshot(
            plan_version=self.version,
            event_note=note,
            allocations=allocs,
            stocks=[s.model_copy(deep=True) for s in self.stocks],
            requests=[r.model_copy(deep=True) for r in self.requests],
            metrics=self._compute_metrics(allocs, self.requests),
        )
        self.history.append(snap)
        return snap

    def run(self, events: List[DisruptionEvent]) -> List[StepSnapshot]:
        self._run_solver_step("Initial dispatch plan")

        for ev in sorted(events, key=lambda e: e.step):
            note = ev.note or ev.event_type.value
            if ev.event_type == EventType.ROAD_BLOCK and ev.edge_id:
                self.network.block_edge(ev.edge_id, blocked=True)
            elif ev.event_type == EventType.ROAD_UNBLOCK and ev.edge_id:
                self.network.block_edge(ev.edge_id, blocked=False)
            elif ev.event_type == EventType.HAZARD_SPIKE and ev.edge_id:
                self.network.update_edge_realtime(
                    ev.edge_id,
                    speed_kmh=ev.speed_kmh,
                    hazard_score=ev.hazard_score,
                )
            elif ev.event_type == EventType.STOCK_UPDATE and ev.hub_node_id and ev.resource_type:
                delta = ev.delta_qty or 0
                for st in self.stocks:
                    if st.hub_node_id == ev.hub_node_id and st.resource_type == ev.resource_type:
                        st.available_qty = max(0, st.available_qty + delta)
            elif ev.event_type == EventType.NEW_REQUEST and ev.new_request is not None:
                req = ev.new_request.model_copy(deep=True)
                if req.idempotency_key not in self.seen_idempotency_keys:
                    self.seen_idempotency_keys.add(req.idempotency_key)
                    self.requests.append(req)
                else:
                    note = f"Duplicate request skipped ({req.request_id})"

            self._run_solver_step(note)

        return self.history