import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.db.database import SessionLocal
from app.db.models import Order

ORDER_LIFECYCLE = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE_STATUSES = {"PLACED", "ACCEPTED"}


class OrderSimulator:
    """Drives PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED and pushes SSE events."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)
        self._tasks: dict[str, asyncio.Task] = {}

    def subscribe(self, order_id: str) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers[order_id].append(q)
        return q

    def unsubscribe(self, order_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        if order_id in self._subscribers and q in self._subscribers[order_id]:
            self._subscribers[order_id].remove(q)

    async def publish(self, order_id: str, payload: dict[str, Any]) -> None:
        for q in list(self._subscribers.get(order_id, [])):
            await q.put(payload)

    def start_order_simulation(self, order_id: str, step_seconds: int | None = None) -> None:
        """Schedule background status transitions if an asyncio loop is running."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if order_id in self._tasks and not self._tasks[order_id].done():
            return
        delay = step_seconds if step_seconds is not None else settings.order_sim_step_seconds
        self._tasks[order_id] = loop.create_task(self._run_lifecycle(order_id, delay))

    async def _run_lifecycle(self, order_id: str, step_seconds: int) -> None:
        for next_status in ORDER_LIFECYCLE[1:]:
            await asyncio.sleep(step_seconds)
            db = SessionLocal()
            try:
                order = db.query(Order).filter(Order.id == order_id).first()
                if not order or order.status == "CANCELLED" or order.status == "DELIVERED":
                    return
                now_iso = datetime.now(timezone.utc).isoformat()
                order.status = next_status
                history = list(order.status_history or [])
                history.append({"status": next_status, "timestamp": now_iso})
                order.status_history = history
                db.commit()

                await self.publish(
                    order_id,
                    {
                        "order_id": order.id,
                        "status": order.status,
                        "timestamp": now_iso,
                        "eta_minutes": 0 if next_status == "DELIVERED" else order.eta_minutes,
                    },
                )
            finally:
                db.close()


order_simulator = OrderSimulator()
