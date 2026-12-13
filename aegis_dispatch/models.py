from enum import Enum
from typing import List
from pydantic import BaseModel, Field


class NodeType(str, Enum):
    HUB = "HUB"
    JUNCTION = "JUNCTION"
    ZONE = "ZONE"


class RequestStatus(str, Enum):
    PENDING = "PENDING"
    PARTIAL = "PARTIAL"
    ASSIGNED = "ASSIGNED"
    REROUTED = "REROUTED"
    FULFILLED = "FULFILLED"


class Node(BaseModel):
    node_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    node_type: NodeType
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)


class RoadEdge(BaseModel):
    edge_id: str = Field(..., min_length=1)
    from_node: str = Field(..., min_length=1)
    to_node: str = Field(..., min_length=1)
    distance_km: float = Field(..., gt=0.0)
    speed_kmh: float = Field(..., gt=0.0)
    hazard_score: float = Field(default=0.0, ge=0.0, le=1.0)
    capacity: int = Field(default=100, ge=0)
    is_blocked: bool = False


class HubStock(BaseModel):
    hub_node_id: str = Field(..., min_length=1)
    resource_type: str = Field(..., min_length=1)
    available_qty: int = Field(..., ge=0)


class DemandRequest(BaseModel):
    request_id: str = Field(..., min_length=1)
    zone_node_id: str = Field(..., min_length=1)
    idempotency_key: str = Field(..., min_length=1)
    resource_type: str = Field(..., min_length=1)
    requested_qty: int = Field(..., gt=0)
    fulfilled_qty: int = Field(default=0, ge=0)
    urgency: int = Field(..., ge=1, le=10)
    status: RequestStatus = RequestStatus.PENDING


class AllocationLine(BaseModel):
    alloc_id: str = Field(..., min_length=1)
    plan_version: int = Field(..., ge=1)
    request_id: str = Field(..., min_length=1)
    hub_node_id: str = Field(..., min_length=1)
    resource_type: str = Field(..., min_length=1)
    qty: int = Field(..., gt=0)
    travel_min: float = Field(..., ge=0.0)
    route_path: List[str] = Field(default_factory=list)
    reason: str = Field(default="")