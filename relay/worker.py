"""Retry/fallback policy for durable jobs."""

import asyncio

from .models import Settings
from .providers import ollama_primary, route, simulate_primary
from .store import Store


async def process_once(store: Store, settings: Settings) -> bool:
    claim = store.claim(settings.lease_seconds, settings.max_attempts)
    if claim is None:
        return False

    primary = ollama_primary(settings.ollama_model) if settings.ollama_model else simulate_primary
    decision, provider, events, transient = await route(
        claim.text, settings, claim.route_version, primary=primary,
        primary_name="ollama" if settings.ollama_model else "primary",
    )
    if decision is not None:
        result = {**decision.model_dump(), "provider": provider}
        store.complete(claim, "done", events, result=result)
    elif transient and claim.attempt < settings.max_attempts:
        store.complete(
            claim,
            "queued",
            events,
            reason="providers_unavailable",
            retry_after=settings.retry_base_seconds * 2 ** (claim.attempt - 1),
        )
    else:
        reason = "providers_unavailable" if transient else (
            "ambiguous_or_no_signal"
            if events[-1].kind == "provider_abstained"
            else "invalid_output"
        )
        store.complete(claim, "needs_review", events, reason=reason)
    return True


async def run_worker(store: Store, settings: Settings, once: bool = False) -> None:
    if once:
        await process_once(store, settings)
        return
    while True:
        if not await process_once(store, settings):
            await asyncio.sleep(settings.poll_seconds)
