from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from aegis_dispatch.cli import build_network, load_scenario
from aegis_dispatch.models import DemandRequest, HubStock
from aegis_dispatch.providers import RealTimeConditionProvider
from aegis_dispatch.simulator import DisasterSimulator, DisruptionEvent, EventType


class LiveTelemetryPayload(BaseModel):
    edge_id: Optional[str] = None
    speed_kmh: Optional[float] = Field(default=None, gt=0.0)
    hazard_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    is_blocked: Optional[bool] = None
    new_request: Optional[DemandRequest] = None
    note: str = "Live API telemetry update"


app = FastAPI(title="AegisDispatch Live API", version="1.0.0")

SCENARIO_PATH = Path("data/sample_scenario.json")
_raw = load_scenario(SCENARIO_PATH)
_net = build_network(_raw)
_provider = RealTimeConditionProvider()
_provider.apply_to_network(_net)

_sim = DisasterSimulator(
    network=_net,
    initial_stocks=[HubStock.model_validate(s) for s in _raw["stocks"]],
    initial_requests=[DemandRequest.model_validate(r) for r in _raw["requests"]],
    use_optimizer=True,
)
_sim.run([DisruptionEvent.model_validate(e) for e in _raw.get("events", [])])


@app.get("/health")
def health() -> Dict[str, Any]:
    latest = _sim.history[-1]
    return {
        "status": "ok",
        "plan_version": latest.plan_version,
        "metrics": latest.metrics,
    }


@app.get("/plan/latest")
def get_latest_plan() -> Dict[str, Any]:
    latest = _sim.history[-1]
    return latest.model_dump()


@app.post("/telemetry/update")
def ingest_telemetry(payload: LiveTelemetryPayload) -> Dict[str, Any]:
    step_num = _sim.version + 1
    events: List[DisruptionEvent] = []

    if payload.edge_id:
        if payload.edge_id not in _sim.network.edges:
            raise HTTPException(status_code=404, detail=f"Unknown edge_id '{payload.edge_id}'")
        if payload.is_blocked is True:
            events.append(
                DisruptionEvent(
                    step=step_num,
                    event_type=EventType.ROAD_BLOCK,
                    edge_id=payload.edge_id,
                    note=payload.note,
                )
            )
        elif payload.is_blocked is False:
            events.append(
                DisruptionEvent(
                    step=step_num,
                    event_type=EventType.ROAD_UNBLOCK,
                    edge_id=payload.edge_id,
                    note=payload.note,
                )
            )

        if payload.speed_kmh is not None or payload.hazard_score is not None:
            events.append(
                DisruptionEvent(
                    step=step_num,
                    event_type=EventType.HAZARD_SPIKE,
                    edge_id=payload.edge_id,
                    speed_kmh=payload.speed_kmh,
                    hazard_score=payload.hazard_score,
                    note=payload.note,
                )
            )

    if payload.new_request is not None:
        events.append(
            DisruptionEvent(
                step=step_num,
                event_type=EventType.NEW_REQUEST,
                new_request=payload.new_request,
                note=payload.note,
            )
        )

    if not events:
        raise HTTPException(status_code=400, detail="No valid telemetry or request provided")

    for ev in sorted(events, key=lambda e: e.step):
        if ev.event_type == EventType.ROAD_BLOCK and ev.edge_id:
            _sim.network.block_edge(ev.edge_id, blocked=True)
        elif ev.event_type == EventType.ROAD_UNBLOCK and ev.edge_id:
            _sim.network.block_edge(ev.edge_id, blocked=False)
        elif ev.event_type == EventType.HAZARD_SPIKE and ev.edge_id:
            _sim.network.update_edge_realtime(
                ev.edge_id,
                speed_kmh=ev.speed_kmh,
                hazard_score=ev.hazard_score,
            )
        elif ev.event_type == EventType.NEW_REQUEST and ev.new_request is not None:
            req = ev.new_request.model_copy(deep=True)
            if req.idempotency_key not in _sim.seen_idempotency_keys:
                _sim.seen_idempotency_keys.add(req.idempotency_key)
                _sim.requests.append(req)

    snap = _sim._run_solver_step(payload.note)
    return snap.model_dump()