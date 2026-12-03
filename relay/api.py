"""HTTP API for submitting and inspecting asynchronous triage jobs."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Response

from .models import Settings, TicketInput
from .store import IdempotencyConflict, Store


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    store = Store(settings.db)
    app = FastAPI(title="ModelRelay", version="0.1.0", description="Durable support-ticket triage")

    @app.get("/healthz")
    def health() -> dict[str, str]:
        with store.connect() as db:
            db.execute("SELECT id FROM tickets LIMIT 1").fetchone()
        return {"status": "ok"}

    @app.post("/v1/tickets", status_code=202)
    def submit(
        ticket: TicketInput,
        response: Response,
        key: Annotated[
            str,
            Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$"),
        ],
    ) -> dict[str, Any]:
        try:
            result = store.submit(key, ticket.text, settings.route_version)
        except IdempotencyConflict as exc:
            raise HTTPException(409, "Idempotency key already belongs to a different ticket") from exc
        response.headers["Location"] = f"/v1/tickets/{result['id']}"
        return result

    @app.get("/v1/tickets/{ticket_id}")
    def ticket_status(ticket_id: UUID) -> dict[str, Any]:
        ticket = store.get(str(ticket_id))
        if ticket is None:
            raise HTTPException(404, "Ticket not found")
        return ticket

    @app.get("/v1/tickets/{ticket_id}/events")
    def ticket_events(ticket_id: UUID) -> dict[str, list[dict[str, Any]]]:
        events = store.events(str(ticket_id))
        if events is None:
            raise HTTPException(404, "Ticket not found")
        return {"events": events}

    @app.get("/metrics")
    def metrics() -> dict[str, dict[str, int]]:
        return store.metrics()

    return app
