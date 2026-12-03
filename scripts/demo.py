#!/usr/bin/env python3
"""Exercise the API and worker with synthetic tickets, never with customer data."""

import argparse
import json
import time
import urllib.error
import urllib.request
from uuid import uuid4


def call(base, path, *, payload=None, key=None):
    request = urllib.request.Request(
        base.rstrip("/") + path,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={} if key is None else {"Content-Type": "application/json", "Idempotency-Key": key},
    )
    with urllib.request.urlopen(request, timeout=3) as response:
        return response.status, json.load(response)


def ticket(base, text, key):
    status, created = call(base, "/v1/tickets", payload={"text": text}, key=key)
    if status != 202:
        raise RuntimeError(f"expected new ticket status 202, received {status}")
    _, duplicate = call(base, "/v1/tickets", payload={"text": text}, key=key)
    if duplicate["id"] != created["id"]:
        raise RuntimeError("an idempotent retry created a second ticket")
    path = "/v1/tickets/" + str(created["id"])
    end = time.monotonic() + 15
    while time.monotonic() < end:
        _, current = call(base, path)
        if current["status"] in {"done", "needs_review"}:
            _, events = call(base, path + "/events")
            return current, events
        time.sleep(0.1)
    raise RuntimeError("worker did not produce a terminal result within 15 seconds")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--expect", choices=["done", "needs_review"], default="done")
    parser.add_argument("--route", choices=["stable-v1", "candidate-v2"])
    args = parser.parse_args()
    base = args.url
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            if call(base, "/healthz")[0] == 200:
                break
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.2)
    else:
        raise RuntimeError(f"API at {base} is unavailable")

    for number, (message, label) in enumerate(
        [
            ("I need a refund for a duplicate invoice.", "billing"),
            ("I can't log in and need to reset my password.", "access"),
        ],
        start=1,
    ):
        result, events = ticket(base, message, str(uuid4()))
        if result["status"] != args.expect:
            raise RuntimeError(f"ticket {number}: expected {args.expect}, got {result['status']}")
        if args.route and result.get("route_version") != args.route:
            raise RuntimeError(f"ticket {number}: unexpected route {result.get('route_version')}")
        if result["status"] == "done" and result["result"]["category"] != label:
            raise RuntimeError(f"ticket {number}: expected category {label}")
        print(json.dumps({"ticket": number, "job": result, "events": events}, indent=2))
    print("PASS: API/worker demo and idempotent submission")


if __name__ == "__main__":
    main()
