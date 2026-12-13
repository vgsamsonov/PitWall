# PitWall | PW 7–8: SaaS data backup and recovery

**Samsonov V.G. · N4251c · ITMO University**

[Short report and results](REPORT.md) · [API evidence](evidence/http.json) · [Measurements](evidence/result.json) · [SQLite backup](evidence/backup/pitwall.bak) · [SHA-256 and snapshot time](evidence/backup/snapshot.json)

## Reproduce the full experiment

Use Linux containers with Docker Desktop or Docker Engine, Git and Python 3.10+ on the host. The scripts use only Python's standard library. The first build needs internet access. No local FastAPI installation is required.

```powershell
git clone --branch pw7-8 --single-branch https://github.com/vgsamsonov/PitWall.git
cd PitWall
py -3 recovery/experiment.py
```

On Linux or macOS use `python3` in place of `py -3`. Run the commands from the repository root. The script builds the existing Dockerfile as `pitwall:pw78`, connects over a random loopback port and uses only the built-in synthetic tenant B key (`X-API-Key: pitwall-demo-tenant-b-pro`). The Pro limit is 10. Tenant A could only hold 3. No PW5–6 instance needs to be running.

1. With an isolated work volume, send five POST requests to `/strategies` and approve Monaco. Read the five JSON objects through the API.
2. Run [snapshot.py](snapshot.py) in backup mode in a helper container. A read transaction pins the snapshot on its first SELECT. SQLite's backup API copies committed data, including committed WAL changes. The test client pauses writes until the host file is verified.
3. Save the standalone file and metadata outside the working volume under `runs/<run-id>/backup/`. Check integrity and SHA-256. Only then add Interlagos and Imola and confirm all seven through HTTP.
4. Record the failure time immediately before stopping the work container. Start the same image on a second empty volume. Check the tenant identity, expect an empty list and seven individual 404 responses.
5. Stop that instance. Run the restore helper against a third, unused volume, with the backup directory mounted read-only. Check the hash, SQLite integrity and foreign keys before opening the restored store. Start PitWall and compare the five complete API objects in ID order. Verify the two missing IDs before writing anything.
6. POST a new strategy, read it by its returned ID, compare both objects and stop the timer. Verify the final list. Each new run writes its measured times and HTTP exchanges to a unique folder under `runs/`. A failed check exits with an error. Repeating the test does not overwrite the submitted evidence.

The script only stops containers it started. Cleanup removes only its own run-labelled volumes, including the detached test store. It never mounts an existing user volume. The backup remains available in the host directory. This simulates loss of a volume on a working host, not loss of the host itself.

## Demonstrate recovery from the submitted backup

```powershell
py -3 recovery/experiment.py --replay recovery/evidence
```

This restores **the submitted snapshot** into a new empty volume without running the initial inserts or using an existing database. It verifies the five original objects, both missing IDs, the new POST and the subsequent GET. The replay logs separate evidence and leaves the original backup unchanged. It does not measure a second failure interval. To restore a different complete run, pass its `runs/<run-id>` folder instead.

## Read the evidence

```powershell
py -3 recovery/show.py
py -3 recovery/show.py 4
```

The first command displays all six saved sections, advancing on Enter. The second prints only the restored records. No Docker access is needed for either. To inspect a new full run, add `--run runs/<run-id>`. Use the original run for the timestamps in the report. The API log includes request method, path, body, tenant, status and response. Its entries are numbered from 1 in the report. Full run timings vary by machine.

The two scripts can also be inspected independently. [experiment.py](experiment.py) manages Docker, API calls and timing. [snapshot.py](snapshot.py) implements the `backup` and `restore` operations with fixed container paths. The helper refuses a pre-existing backup or a non-empty restore destination. The container database is `/app/data/pitwall.db`. The host backup is not a copy of the running volume directory.
