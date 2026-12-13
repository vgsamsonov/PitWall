"""Run against a fresh, isolated PitWall server with the two public demo keys."""
import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

KEY = {"A": "pitwall-demo-tenant-a-basic", "B": "pitwall-demo-tenant-b-pro",
       "invalid": "wrong-demo-key"}
ROUTE = "/strategies"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--out", type=Path, default=Path("runs"))
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    records, lines = [], []

    def show(message):
        print(message, flush=True)
        lines.append(message)

    def call(who, method, path, expected, body=None):
        headers = {"X-API-Key": KEY[who]} if who else {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = Request(args.url + path, data=data, headers=headers, method=method)
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            actual = response.status
        value = json.loads(raw) if raw else None
        records.append(dict(utc=datetime.now(timezone.utc).isoformat(), check=stage,
                            tenant=who, method=method, path=path, headers=headers, body=body,
                            expected=expected, actual=actual, response=value))
        allowed = expected if isinstance(expected, list) else [expected]
        require(actual in allowed, f"{who} {method} {path}: expected {expected}, got {actual}: {value}")
        return value

    def payload(circuit):
        return dict(circuit=circuit, start_tyres="Medium", pit_stop_lap=20, second_tyres="Hard")

    def create(who, circuit):
        body = payload(circuit)
        item = call(who, "POST", ROUTE, 201, body)
        require(item["status"] == "Draft" and all(item[k] == v for k, v in body.items()), item)
        return item

    def listing(who, count):
        rows = call(who, "GET", ROUTE, 200)
        require(len(rows) == count, f"Expected {count} records for {who}, found {len(rows)}")
        return rows

    def reject(who, plan, n, before):
        error = call(who, "POST", ROUTE, 403, payload(f"Attempt {n+1}"))
        require(error == {"detail": f"{plan} plan limit reached: {n} strategies."}, error)
        require(listing(who, n) == before, "List changed after rejection")

    stage = "setup"
    for attempt in range(60):
        try:
            require(call(None, "GET", "/health", 200) == {"status": "ok"}, "Health failed")
            break
        except URLError:
            if attempt == 59:
                raise
            time.sleep(0.5)

    show("01  NORMAL USE   |   fresh database")
    for who, name, plan, limit in [("A", "Red Apex Racing", "Basic", 3),
                                    ("B", "Blue Velocity Racing", "Pro", 10)]:
        me = call(who, "GET", "/me", 200)
        require((me["name"], me["plan"], me["strategy_limit"]) == (name, plan, limit), me)
        listing(who, 0)
        show(f"{who}  {name}  |  {plan}  |  0/{limit}")
    stage = "normal"
    drafts = {"A": create("A", "Monaco"), "B": create("B", "Silverstone")}
    for who, draft in drafts.items():
        path = f"{ROUTE}/{draft['id']}"
        require(listing(who, 1) == [draft], "List contains wrong tenant data")
        require(call(who, "GET", path, 200) == draft, "Read mismatch")
        approved = call(who, "PATCH", path, 200)
        require(approved == {**draft, "status": "Approved", "updated_at": approved["updated_at"]},
                "Approval changed the strategy")
        require(call(who, "GET", path, 200) == approved, "Approval not saved")
        show(f"{who}  {path}  {draft['circuit']}  |  POST 201 Draft, list 200 (own only), GET 200")
        show(f"{who}  PATCH 200 Approved  |  GET 200 Approved")
    show("PASS  Both teams completed the workflow.")

    stage = "isolation"
    show("\n02  TENANT ISOLATION")
    path = f"{ROUTE}/{drafts['B']['id']}"
    before = call("B", "GET", path, 200)
    show(f"B  GET {path}  200  {before['circuit']}  {before['status']}")
    denied = call("A", "GET", path, 404)
    require(denied == {"detail": "Strategy not found."}, denied)
    show(f"A  GET {path}  404  {denied['detail']}")
    after = call("B", "GET", path, 200)
    require(before == after, "B's record changed")
    show(f"B  GET {path}  200  {after['circuit']}  {after['status']}")
    show("PASS  All response fields match, including both timestamps.")

    stage = "limits"
    show("\n03  PLAN LIMITS")
    for who in ("A", "B"):
        for i in (2, 3):
            create(who, f"{who} Circuit {i}")
        show(f"{who}  POST #2 and #3  201 Draft")
    a3, b3 = listing("A", 3), listing("B", 3)
    reject("A", "Basic", 3, a3)
    show("A  Basic  POST #4   403  |  3 -> 3  |  list unchanged")
    fourth = create("B", "Attempt 4")
    require(listing("B", 4) == [fourth] + b3, "B fourth creation failed")
    show("B  Pro    POST #4   201  |  3 -> 4")
    for i in range(5, 11):
        create("B", f"B Circuit {i}")
    reject("B", "Pro", 10, listing("B", 10))
    show("B  Pro    POST #11  403  |  10 -> 10  |  list unchanged")
    show("PASS  Both plans enforce the stored strategy count.")

    stage = "additional"
    show("\n04  ADDITIONAL CHECKS")
    for key in (None, "invalid"):
        call(key, "GET", ROUTE, 401)
    for extra in ({"tenant_id": 2}, {"pit_stop_lap": 0}, {"start_tyres": "Rain"}):
        call("A", "POST", ROUTE, 422, {**payload("Invalid"), **extra})
    show("Missing/invalid key 401  |  owner override, lap and tyres 422")
    target = f"{ROUTE}/{fourth['id']}"
    for method in ("PATCH", "DELETE"):
        require(call("A", method, target, 404) == denied, "Foreign data exposed")
    require(call("B", "GET", target, 200) == fourth, "B draft changed")
    call("B", "DELETE", target, 204)
    listing("B", 9)
    call("B", "GET", target, 404)
    create("B", "Replacement")
    listing("B", 10)
    show("Foreign PATCH/DELETE 404  |  owner DELETE 204  |  slot reused 201")
    for method in ("PATCH", "DELETE"):
        call("B", method, path, 409)
    require(call("B", "GET", path, 200) == before, "Approved record changed")
    call("A", "DELETE", f"{ROUTE}/{a3[0]['id']}", 204)
    listing("A", 2)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda i: call("A", "POST", ROUTE, [201, 403],
                                                payload(f"Concurrent {i}")), range(6)))
    require(sum("id" in r for r in results) == 1, results)
    listing("A", 3)
    show("Approved PATCH/DELETE 409  |  6 requests for 1 slot: 1 x 201, 5 x 403")
    show(f"PASS  All checks passed. {len(records)} HTTP exchanges saved.")
    (args.out / "http.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    (args.out / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
