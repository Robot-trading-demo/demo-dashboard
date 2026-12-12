from __future__ import annotations

import functools
import json
import os
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, TypeVar

F = TypeVar("F", bound=Callable[..., Any])


@dataclass
class LatencyRecord:
    operation: str
    duration_ms: float
    timestamp_iso: str
    status: str = "ok"
    metadata: Optional[Dict[str, Any]] = None


@dataclass
class AlertEvent:
    code: str
    severity: str
    message: str
    timestamp_iso: str
    channels: List[str]
    context: Optional[Dict[str, Any]] = None


class ObservabilityStore:
    """Stockage thread-safe en mémoire et sur disque des mesures de latence et alertes."""

    def __init__(
        self,
        max_records: int = 500,
        log_dir: Optional[Path] = None,
        slow_threshold_ms: float = 1500.0,
    ) -> None:
        self._lock = threading.Lock()
        self._latencies: Deque[LatencyRecord] = deque(maxlen=max_records)
        self._alerts: Deque[AlertEvent] = deque(maxlen=max_records)
        self.slow_threshold_ms = slow_threshold_ms
        self.log_dir = Path(log_dir) if log_dir else Path("logs_observabilite")
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._latency_file = self.log_dir / "latence_metriques.jsonl"
        self._alerts_file = self.log_dir / "alertes_evenements.jsonl"

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    def record_latency(
        self,
        operation: str,
        duration_ms: float,
        status: str = "ok",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> LatencyRecord:
        record = LatencyRecord(
            operation=operation,
            duration_ms=round(duration_ms, 2),
            timestamp_iso=self._now_iso(),
            status=status,
            metadata=metadata or {},
        )
        with self._lock:
            self._latencies.append(record)
            self._append_jsonl(self._latency_file, asdict(record))
        return record

    def emit_alert(
        self,
        code: str,
        message: str,
        severity: str = "warning",
        channels: Optional[Iterable[str]] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> AlertEvent:
        event = AlertEvent(
            code=code,
            severity=severity,
            message=message,
            timestamp_iso=self._now_iso(),
            channels=list(channels) if channels else ["local_log"],
            context=context or {},
        )
        with self._lock:
            self._alerts.append(event)
            self._append_jsonl(self._alerts_file, asdict(event))
        return event

    @staticmethod
    def _append_jsonl(path: Path, payload: Dict[str, Any]) -> None:
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def get_latencies(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._latencies)[-limit:]
        return [asdict(item) for item in reversed(items)]

    def get_alerts(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._alerts)[-limit:]
        return [asdict(item) for item in reversed(items)]

    def summary_stats(self) -> Dict[str, Any]:
        with self._lock:
            durations = [r.duration_ms for r in self._latencies]
            slow_count = sum(1 for d in durations if d > self.slow_threshold_ms)
            alert_count = len(self._alerts)

        if not durations:
            return {
                "count": 0,
                "avg_ms": 0.0,
                "max_ms": 0.0,
                "p95_ms": 0.0,
                "slow_count": 0,
                "alerts_count": alert_count,
            }

        sorted_d = sorted(durations)
        p95_index = min(len(sorted_d) - 1, int(0.95 * (len(sorted_d) - 1)))
        return {
            "count": len(durations),
            "avg_ms": round(sum(durations) / len(durations), 2),
            "max_ms": round(max(durations), 2),
            "p95_ms": round(sorted_d[p95_index], 2),
            "slow_count": slow_count,
            "alerts_count": alert_count,
        }


default_store = ObservabilityStore(
    slow_threshold_ms=float(os.getenv("LATENCY_SLOW_THRESHOLD_MS", "1500.0"))
)


class mesurer_latence:
    """Context manager pour mesurer la latence d'un bloc de code."""

    def __init__(
        self,
        operation: str,
        store: ObservabilityStore = default_store,
        metadata: Optional[Dict[str, Any]] = None,
        alert_on_slow: bool = True,
    ) -> None:
        self.operation = operation
        self.store = store
        self.metadata = metadata or {}
        self.alert_on_slow = alert_on_slow
        self._start = 0.0
        self.elapsed_ms = 0.0

    def __enter__(self) -> "mesurer_latence":
        self._start = time.perf_counter()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.elapsed_ms = (time.perf_counter() - self._start) * 1000.0
        status = "error" if exc_type is not None else "ok"
        meta = dict(self.metadata)
        if exc_type is not None:
            meta["error"] = str(exc_val)

        self.store.record_latency(
            operation=self.operation,
            duration_ms=self.elapsed_ms,
            status=status,
            metadata=meta,
        )

        if self.alert_on_slow and self.elapsed_ms > self.store.slow_threshold_ms:
            self.store.emit_alert(
                code="LATENCE_ELEVEE",
                severity="warning",
                message=f"{self.operation} a pris {self.elapsed_ms:.1f} ms (seuil: {self.store.slow_threshold_ms:.1f} ms)",
                context={"operation": self.operation, "duration_ms": self.elapsed_ms},
            )


def tracer_latence(
    operation_name: Optional[str] = None,
    store: ObservabilityStore = default_store,
) -> Callable[[F], F]:
    """Décorateur pour tracer automatiquement la latence d'une fonction."""

    def decorator(func: F) -> F:
        op = operation_name or func.__name__

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with mesurer_latence(op, store=store):
                return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator


class ObservabilityLatencyMiddleware:
    """Middleware ASGI léger (compatible FastAPI/Starlette) ajoutant X-Process-Time-Ms."""

    def __init__(self, app: Any, store: ObservabilityStore = default_store) -> None:
        self.app = app
        self.store = store

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET")
        path = scope.get("path", "/")
        start = time.perf_counter()

        async def send_wrapper(message: Dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                headers = list(message.get("headers", []))
                headers.append((b"x-process-time-ms", f"{elapsed_ms:.2f}".encode("latin-1")))
                message = {**message, "headers": headers}
                self.store.record_latency(
                    operation=f"HTTP {method} {path}",
                    duration_ms=elapsed_ms,
                    status="ok",
                )
                if elapsed_ms > self.store.slow_threshold_ms:
                    self.store.emit_alert(
                        code="HTTP_LATENCE_ELEVEE",
                        severity="warning",
                        message=f"{method} {path} : {elapsed_ms:.1f} ms",
                    )
            await send(message)

        await self.app(scope, receive, send_wrapper)


def _seed_demo_data(store: ObservabilityStore) -> None:
    """Injecte quelques mesures d'exemple si le store est vide en mode démo."""
    if store.summary_stats()["count"] > 0:
        return
    samples = [
        ("fetch_market_bars", 142.4, "ok", {"source": "cache_ttl_45s"}),
        ("evaluate_agents_graph", 388.9, "ok", {"agents": 4}),
        ("route_order_execution", 615.2, "ok", {"slippage_bps": 1.8}),
        ("refresh_dashboard_state", 1640.0, "ok", {"view": "portfolio"}),
    ]
    for op, ms, status, meta in samples:
        store.record_latency(op, ms, status=status, metadata=meta)
    store.emit_alert(
        code="DEMO_INIT",
        severity="info",
        message="Module d'observabilité et latence initialisé en mode démo.",
        channels=["dashboard", "jsonl"],
    )


def render_observabilite_latence_dashboard(
    store: ObservabilityStore = default_store,
    allow_demo_seed: bool = True,
) -> None:
    """Rend une vue complète Observabilité & Latence dans une application Streamlit."""
    import streamlit as st

    if allow_demo_seed:
        _seed_demo_data(store)

    st.subheader("Observabilité & Latence")

    col_ctrl1, col_ctrl2, col_ctrl3 = st.columns([2, 2, 2])
    with col_ctrl1:
        threshold = st.number_input(
            "Seuil alerte latence (ms)",
            min_value=50.0,
            max_value=10000.0,
            value=float(store.slow_threshold_ms),
            step=50.0,
        )
        store.slow_threshold_ms = float(threshold)

    with col_ctrl2:
        if st.button("Simuler mesure de latence", use_container_width=True):
            with mesurer_latence("sim_check_pipeline", store=store):
                time.sleep(0.08)
            st.rerun()

    with col_ctrl3:
        if st.button("Émettre alerte test", use_container_width=True):
            store.emit_alert(
                code="TEST_ALERTE_MANUELLE",
                severity="warning",
                message="Alerte déclenchée manuellement depuis le dashboard démo.",
                channels=["dashboard", "jsonl"],
            )
            st.rerun()

    stats = store.summary_stats()
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Mesures", stats["count"])
    m2.metric("Latence moy.", f"{stats['avg_ms']} ms")
    m3.metric("P95", f"{stats['p95_ms']} ms")
    m4.metric("Max", f"{stats['max_ms']} ms")
    m5.metric("Alertes", stats["alerts_count"])

    st.markdown("#### Historique récent des latences")
    latencies = store.get_latencies(limit=50)
    if latencies:
        st.dataframe(latencies, use_container_width=True, hide_index=True)
    else:
        st.info("Aucune mesure de latence enregistrée pour le moment.")

    st.markdown("#### Journal des alertes")
    alerts = store.get_alerts(limit=50)
    if alerts:
        st.dataframe(alerts, use_container_width=True, hide_index=True)
    else:
        st.info("Aucune alerte enregistrée.")


if __name__ == "__main__":
    import streamlit as st

    st.set_page_config(page_title="Observabilité & Latence", layout="wide")
    render_observabilite_latence_dashboard()