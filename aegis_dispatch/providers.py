import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from aegis_dispatch.graph import RoadNetwork


class RealTimeConditionProvider:
    def __init__(
        self,
        cache_path: Path = Path("data/realtime_cache.json"),
        timeout_sec: float = 2.5,
    ) -> None:
        self.cache_path = cache_path
        self.timeout_sec = timeout_sec

    def fetch_live_overrides(self, url: Optional[str]) -> Optional[Dict[str, Dict[str, Any]]]:
        if not url:
            return None
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "AegisDispatch/1.0", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            edges_data = raw.get("edges") if isinstance(raw, dict) else None
            if not isinstance(edges_data, dict):
                return None
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            with self.cache_path.open("w", encoding="utf-8") as f:
                json.dump(edges_data, f, indent=2)
            return edges_data
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None

    def load_cached_overrides(self) -> Optional[Dict[str, Dict[str, Any]]]:
        if not self.cache_path.exists():
            return None
        try:
            with self.cache_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (ValueError, OSError):
            return None

    def apply_to_network(
        self, network: RoadNetwork, live_url: Optional[str] = None
    ) -> Dict[str, str]:
        overrides = self.fetch_live_overrides(live_url)
        source = "live_api"
        if overrides is None:
            overrides = self.load_cached_overrides()
            source = "cache" if overrides is not None else "static_fallback"

        applied_count = 0
        if overrides:
            for edge_id, cfg in overrides.items():
                if edge_id not in network.edges or not isinstance(cfg, dict):
                    continue
                speed_kmh = cfg.get("speed_kmh")
                hazard_score = cfg.get("hazard_score")
                is_blocked = cfg.get("is_blocked")
                network.update_edge_realtime(
                    edge_id=edge_id,
                    speed_kmh=float(speed_kmh) if speed_kmh is not None else None,
                    hazard_score=float(hazard_score) if hazard_score is not None else None,
                    is_blocked=bool(is_blocked) if is_blocked is not None else None,
                )
                applied_count += 1

        return {"source": source, "edges_updated": str(applied_count)}