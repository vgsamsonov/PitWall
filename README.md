# PitWall

## Practical Works 7–8 | SaaS data backup and recovery

[Experiment instructions](recovery/README.md) · [Short report with API output](recovery/REPORT.md) · [Backup](recovery/evidence/backup/pitwall.bak) · [HTTP log](recovery/evidence/http.json)

From the root of this branch, run `py -3 recovery/experiment.py` for the full experiment or `py -3 recovery/experiment.py --replay recovery/evidence` to restore the submitted snapshot into a fresh Docker volume. Use `python3` on Linux. Both commands manage their own containers and do not require the manual setup below.

## Practical Works 5–6 | Original service

**Cloud Computing · Practical Works 5 and 6 · Samsonov V.G. · N4251c · ITMO University**

PitWall is a local multi-tenant HTTP service for sim-racing teams. Red Apex Racing and Blue Velocity Racing share one FastAPI process and SQLite database. Each team saves, reviews and approves its own tyre and pit-stop strategies. Only synthetic data and local demonstration keys are used.

- [62 recorded HTTP exchanges](evidence/http.json) · [Test summary](evidence/summary.txt) · [Docker runtime](evidence/runtime.txt)
- [API source](app/main.py) · [Dockerfile](Dockerfile) · [Test client](tests/acceptance.py)

## 1. Build from source and start

Use Docker Desktop in Linux container mode or Docker Engine on Linux. Start Docker first. The first build needs internet access to pull Python and install dependencies. Use the repository root as the working directory. You can also extract the source archive and skip the clone step.

```sh
git clone https://github.com/vgsamsonov/PitWall.git
cd PitWall
docker build -t pitwall:pw6 .
docker run -d --name pitwall-pw6 -p 127.0.0.1:8016:8000 -v pitwall-pw6-data:/app/data pitwall:pw6
docker ps --filter name=pitwall-pw6
```

Open [health](http://127.0.0.1:8016/health) and [Swagger UI](http://127.0.0.1:8016/docs). The health endpoint returns `{"status":"ok"}`. If a container called `pitwall-pw6` already exists, use `docker start pitwall-pw6` to resume it. Use `docker stop pitwall-pw6` to stop it. To switch to a rebuilt image, stop and remove only that container with `docker rm pitwall-pw6` and repeat the run command with the same named volume.

On first startup `init_db()` creates `/app/data/pitwall.db`, its tables and indexes. It seeds two tenants and active key hashes. A new volume starts with zero strategies. Restarts keep data. Use a different container name, host port and new volume name for an independent manual demo. The acceptance runner creates an isolated database each time.

| Tenant | Database ID | Plan | Capacity | Demo X-API-Key |
| --- | ---: | --- | ---: | --- |
| A · Red Apex Racing | 1 | Basic | 3 | `pitwall-demo-tenant-a-basic` |
| B · Blue Velocity Racing | 2 | Pro | 10 | `pitwall-demo-tenant-b-pro` |

These keys are intentionally public test fixtures. Keep the demo bound to localhost. Optional environment variables `PITWALL_DEMO_TOKEN_A` and `PITWALL_DEMO_TOKEN_B` override the two keys on startup. They must be distinct and non-empty. The automated test uses the defaults. `PITWALL_DB` sets the SQLite path.

## 2. Make requests as each team

In Swagger, choose **Authorize**, enter a key, and execute `GET /me` to verify the identity. Use **Logout** in that same dialog before entering the other key. Alternatively run this Windows PowerShell example once on an empty manual database. It captures the actual IDs returned by the service.

```powershell
$base = 'http://127.0.0.1:8016'
$A = @{'X-API-Key'='pitwall-demo-tenant-a-basic'}
$B = @{'X-API-Key'='pitwall-demo-tenant-b-pro'}
function New-PitWallStrategy($headers, $circuit) {
    $json = @{circuit=$circuit; start_tyres='Medium'; pit_stop_lap=20; second_tyres='Hard'} | ConvertTo-Json
    Invoke-RestMethod "$base/strategies" -Headers $headers -Method Post -ContentType 'application/json' -Body $json
}
Invoke-RestMethod "$base/me" -Headers $A
Invoke-RestMethod "$base/me" -Headers $B
$red = New-PitWallStrategy $A 'Monaco'
$blue = New-PitWallStrategy $B 'Silverstone'
Invoke-RestMethod "$base/strategies" -Headers $A
Invoke-RestMethod "$base/strategies" -Headers $B
Invoke-RestMethod "$base/strategies/$($red.id)" -Headers $A
Invoke-RestMethod "$base/strategies/$($blue.id)" -Headers $B
Invoke-RestMethod "$base/strategies/$($red.id)" -Headers $A -Method Patch
Invoke-RestMethod "$base/strategies/$($blue.id)" -Headers $B -Method Patch
```

Compare B's complete response before and after A's rejected request.

```powershell
$target = "$base/strategies/$($blue.id)"
$before = Invoke-RestMethod $target -Headers $B
try { Invoke-RestMethod $target -Headers $A -ErrorAction Stop }
catch { [int]$_.Exception.Response.StatusCode }
$after = Invoke-RestMethod $target -Headers $B
($before | ConvertTo-Json) -ceq ($after | ConvertTo-Json)
```

Expected output is `404` and `True`. Continue from one saved record per tenant to compare the fourth attempt.

```powershell
foreach ($n in 2,3) {
    New-PitWallStrategy $A "Red $n"
    New-PitWallStrategy $B "Blue $n"
}
try { New-PitWallStrategy $A 'Attempt 4' }
catch { [int]$_.Exception.Response.StatusCode }
New-PitWallStrategy $B 'Attempt 4'
(Invoke-RestMethod "$base/strategies" -Headers $A).Count
(Invoke-RestMethod "$base/strategies" -Headers $B).Count
```

Basic receives 403 and remains at three. Pro receives a new Draft and reaches four.

## 3. Reproduce the acceptance run

On Windows, run from the project root. Docker is the only service required. The runner builds the image, starts a new container without a host port or persistent volume, copies in the standard-library Python client, runs the checks over HTTP inside the container, saves the results under `runs/pitwall-check-*/` and removes that temporary container. A failure raises an error. The manual demo and submitted evidence are untouched.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run-tests.ps1
```

On Linux with Python 3.10+ and Docker, use a fresh temporary server. The client waits for readiness.

```sh
docker build -t pitwall:pw6 .
(
  set -e
  cid=$(docker run -d --rm -p 127.0.0.1:18016:8000 pitwall:pw6)
  trap 'docker stop "$cid" >/dev/null' EXIT
  python3 tests/acceptance.py --url http://127.0.0.1:18016 --out "runs/$cid"
)
```

The saved JSON is an ordered array. Numbers below start at 1. Each entry contains UTC time, test phase, tenant label, method, path, demo header, request body, expected and actual status and the parsed response. A 204 response has a null body. For concurrent requests either 201 or 403 is permitted individually, with exactly one success required overall.

| Check | Expected | Observed on 13 Dec 2026 | Evidence |
| --- | --- | --- | --- |
| Initialisation | Both teams have their assigned plan and empty lists | Health 200, Basic 0/3, Pro 0/10 | 1–5 |
| Normal use | Both create, list, read, approve and verify | Both 201 → 200 → 200 → 200 → 200. Only their own records appeared | 6–15 |
| Isolation | B can read, A is denied, B retains the intact record | B 200 → A 404 → B 200 for ID 2. All eight fields matched | 16–18 |
| Different limits | A stops at 3. B can store 4 | Both reached 3. A got 403 with the same three records. B got 201 and had four | 19–28 |
| Pro boundary | Allow ten, reject eleven | 403, all ten records intact | 29–37 |
| Additional checks | Reject invalid identity/input and foreign writes, protect approved plans, serialize writes | 401, 422, 404, 409 as applicable. Owner freed and reused a slot. One of six simultaneous requests took the last slot | 38–62 |

## 4. API and changes since PW5

- `GET /` and `GET /health` are public. `GET /me` requires an active key and returns the authenticated tenant and allowance. Missing or invalid keys return 401.
- `POST /strategies` requires a circuit of 2–100 trimmed characters, `start_tyres` and `second_tyres` chosen from Soft, Medium or Hard, and an integer `pit_stop_lap` of 1–100. Unknown fields including `tenant_id` return 422. A successful request returns 201 Draft.
- `GET /strategies` lists the team's records newest first. `GET /strategies/{id}` reads a single record. `PATCH /strategies/{id}` approves a Draft without a body. `DELETE /strategies/{id}` removes a Draft and returns 204. Repeated approval and deletion of an Approved record return 409.
- Ownership comes from the active key hash joined to the tenant. All single-record operations match both the strategy ID and tenant ID. Foreign and missing IDs return the same 404. Count and list operations filter by the authenticated tenant. Both statuses occupy one slot each.
- The implementation adds account lookup, draft deletion, a generated internal title, description, UTC timestamps and plan-specific 403 messages. SQLite uses `BEGIN IMMEDIATE` to keep the count and insertion in a single transaction. These changes preserve the PW5 workflow and both limits. No billing or live motorsport data is involved.
