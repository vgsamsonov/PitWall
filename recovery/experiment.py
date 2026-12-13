"""Run PW7-8 in isolated Docker volumes using only Python's standard library."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
KEY = "pitwall-demo-tenant-b-pro"
RTO, RPO = 60, 300  # Proposed targets in seconds, set before the run.
PLANS = [
    ("Monaco", "Medium", 20, "Hard"),
    ("Suzuka", "Soft", 14, "Medium"),
    ("Monza", "Medium", 23, "Hard"),
    ("Spa", "Hard", 26, "Medium"),
    ("Silverstone", "Soft", 16, "Hard"),
    ("Interlagos", "Medium", 24, "Soft"),
    ("Imola", "Hard", 28, "Medium"),
    ("Zandvoort", "Soft", 18, "Medium"),
]
http = build_opener(ProxyHandler({}))


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def seconds(end, start):
    parse = datetime.fromisoformat
    return round((parse(end) - parse(start)).total_seconds(), 3)


def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def docker(*args, stdin=None):
    cli = shutil.which("docker")
    if not cli and os.name == "nt":
        cli = str(Path(os.environ["LOCALAPPDATA"]) / "Programs/DockerDesktop/resources/bin/docker.exe")
    if not cli:
        raise RuntimeError("Start Docker and install its CLI first")
    result = subprocess.run([cli, *args], input=stdin, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=300)
    check(result.returncode == 0, result.stderr.decode(errors="replace")[-1800:])
    return result.stdout.decode().strip()


def describe(records):
    lines = ["ID   Circuit        Start     Lap   Next      Status"]
    for row in sorted(records, key=lambda x: x["id"]):
        lines.append(f"{row['id']:>2}   {row['circuit']:<14} {row['start_tyres']:<9} "
                     f"{row['pit_stop_lap']:>3}   {row['second_tyres']:<9} {row['status']}")
    return lines


class Lab:
    def __init__(self):
        self.tag = "pw78-" + uuid.uuid4().hex[:12]
        self.out = ROOT / "runs" / self.tag
        self.out.mkdir(parents=True)
        self.container = None
        self.volumes = {}
        self.log = []
        self.stage = ""
        self.image = ""
        self.screens = []

    def screen(self, title, *lines):
        block = "\n".join([title, *lines])
        print(block, end="\n\n", flush=True)
        self.screens.append(block)
        (self.out / "screens.txt").write_text("\n\n".join(self.screens) + "\n", encoding="utf-8")

    def build(self):
        print("Building the PitWall image from source...", flush=True)
        docker("build", "-q", "-t", "pitwall:pw78", str(ROOT))
        self.image = docker("image", "inspect", "-f", "{{.Id}}", "pitwall:pw78")
        self.engine = docker("version", "-f", "{{.Server.Version}}")

    def volume(self, stage):
        # Docker assigns a fresh anonymous volume. No existing volume name is accepted.
        vol = docker("volume", "create", "--label", "pitwall.experiment=" + self.tag)
        self.volumes[stage] = vol
        return vol

    def snapshot(self, action, vol, folder):
        # SQLite may create WAL sidecars even for connections opened with mode=ro.
        backup_mode = ":ro" if action == "restore" else ""
        value = docker("run", "--rm", "-i", "-v", vol + ":/app/data",
                       "-v", str(folder.resolve()) + ":/backup" + backup_mode,
                       self.image, "python", "-", action, stdin=(HERE / "snapshot.py").read_bytes())
        return json.loads(value)

    def start(self, stage, vol):
        self.stage = stage
        self.container = docker("run", "-d", "--label", "pitwall.experiment=" + self.tag,
                                "-v", vol + ":/app/data", "-p", "127.0.0.1::8000", self.image)
        addr = docker("port", self.container, "8000/tcp")
        check(addr.startswith("127.0.0.1:"), "Expected a loopback-only port")
        self.url = "http://" + addr
        deadline = time.monotonic() + 40
        while True:
            try:
                if self.request("GET", "/health") == {"status": "ok"}:
                    break
            except (URLError, ConnectionError, TimeoutError):
                pass
            if time.monotonic() > deadline:
                raise TimeoutError("PitWall did not become ready")
            time.sleep(0.10)
        who = self.request("GET", "/me")
        check((who["id"], who["plan"], who["strategy_limit"]) == (2, "Pro", 10), who)

    def stop(self):
        if self.container:
            docker("stop", "-t", "5", self.container)
            docker("rm", self.container)
            self.container = None

    def close(self):
        self.stop()
        for vol in self.volumes.values():
            label = docker("volume", "inspect", "-f", '{{index .Labels "pitwall.experiment"}}', vol)
            check(label == self.tag, "Volume owner mismatch")
            docker("volume", "rm", vol)

    def request(self, method, path, expected=200, body=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {"X-API-Key": KEY, "Content-Type": "application/json"}
        req = Request(self.url + path, method=method, headers=headers, data=data)
        try:
            response = http.open(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            value = json.load(response)
            actual = response.status
        self.log.append(dict(utc=utc(), stage=self.stage, tenant="B", method=method, path=path,
                             body=body, status=actual, response=value))
        check(actual == expected, f"{method} {path}: {actual}, expected {expected}: {value}")
        return value

    def create(self, spec):
        body = dict(zip(("circuit", "start_tyres", "pit_stop_lap", "second_tyres"), spec))
        row = self.request("POST", "/strategies", 201, body)
        check(row["status"] == "Draft" and all(row[k] == v for k, v in body.items()), row)
        return row

    def listing(self, expected):
        rows = self.request("GET", "/strategies")
        ordered = sorted(rows, key=lambda r: r["id"])
        check(ordered == expected, f"{self.stage}: strategy contents differ")
        return ordered

    def missing(self, records):
        for row in records:
            error = self.request("GET", f"/strategies/{row['id']}", 404)
            check(error == {"detail": "Strategy not found."}, error)

    def recover(self, folder, five, later):
        vol = self.volume("recovered")
        verified = self.snapshot("restore", vol, folder)
        self.start("recovered", vol)
        rows = self.listing(five)
        self.missing(later)
        self.screen("04  RESTORED ON A CLEAN VOLUME",
                    f"Volume {vol[:12]} | SHA-256 and integrity_check OK",
                    "GET /strategies  200  |  5 records  |  all 8 fields match per record",
                    *describe(rows), "GET /strategies/6 and /strategies/7  404  |  both later plans absent")
        new = self.create(PLANS[7])
        read = self.request("GET", f"/strategies/{new['id']}")
        check(read == new, "New record did not round-trip")
        done = utc()
        elapsed_end = time.monotonic()
        final = self.listing(five + [new])
        check(not {r["circuit"] for r in final} & {r["circuit"] for r in later}, "Lost plans reappeared")
        self.screen("05  WRITE AND READ AFTER RESTORE",
                    f"POST /strategies  201  |  {new['circuit']}  |  new ID {new['id']}",
                    f"GET /strategies/{new['id']}  200  |  response equals POST result",
                    *describe([read]), f"Verified: {done}",
                    "Final count: 6  |  Interlagos and Imola still absent")
        return verified, done, elapsed_end

    def experiment(self):
        vol = self.volume("working")
        self.start("working", vol)
        self.listing([])
        five = [self.create(p) for p in PLANS[:5]]
        check([r["id"] for r in five] == list(range(1, 6)), "Unexpected initial IDs")
        five[0] = self.request("PATCH", "/strategies/1")
        check(five[0]["status"] == "Approved", "Approval failed")
        self.listing(five)
        folder = self.out / "backup"
        folder.mkdir()
        t = utc()
        meta = self.snapshot("backup", vol, folder)
        snap = meta["snapshot_utc"]
        finished = utc()
        check(t <= snap <= finished, "Docker and host clocks disagree. Synchronise them.")
        check(meta["strategies"] == 5, "Incorrect snapshot size")
        check(hashlib.sha256((folder / "pitwall.bak").read_bytes()).hexdigest() == meta["sha256"],
              "The host backup does not match the snapshot")
        self.screen("01  BACKUP  |  Tenant B, Pro  |  Docker " + self.engine,
                    f"Volume {vol[:12]} | GET /strategies  200  |  5 records", *describe(five),
                    "SQLite snapshot: " + snap, "Host file: runs/" + self.tag + "/backup/pitwall.bak",
                    "Integrity: ok  |  SHA-256: " + meta["sha256"][:16] + "...")
        self.stage = "before_failure"
        later = [self.create(p) for p in PLANS[5:7]]
        seven = self.listing(five + later)
        check([r["id"] for r in later] == [6, 7], "Unexpected later IDs")
        self.screen("02  BEFORE FAILURE  |  GET /strategies  200  |  7 records",
                    *describe(seven), "Added after backup: 6 Interlagos and 7 Imola")

        # Start before the first stop. No service is left running on the original volume.
        failure = utc()
        start = time.monotonic()
        self.stop()
        empty = self.volume("empty")
        self.start("empty", empty)
        self.listing([])
        self.missing(seven)
        self.screen("03  SIMULATED LOSS  |  new empty volume " + empty[:12],
                    "Failure started: " + failure, "GET /me          200  |  Tenant B, Pro",
                    "GET /strategies  200  |  []  |  0 records",
                    "GET /strategies/1 through /strategies/7  |  404 for all seven IDs")
        self.stop()
        verified, done, end = self.recover(folder, five, later)
        elapsed = seconds(done, failure)
        window = seconds(failure, snap)
        check(abs(elapsed - (end - start)) < 0.1 and window >= 0, "Clock discontinuity")
        rto = "MET" if elapsed <= RTO else "MISSED"
        rpo = "MET" if window <= RPO else "MISSED"
        result = dict(run=self.tag, image=self.image, docker_engine=self.engine, volumes=self.volumes,
                      snapshot_utc=snap, backup_completed_utc=finished, failure_utc=failure,
                      verified_utc=done, recovery_seconds=elapsed, loss_window_seconds=window,
                      rto_seconds=RTO, rpo_seconds=RPO, rto=rto, rpo=rpo,
                      lost_ids=[r["id"] for r in later], lost_count=len(seven)-len(five),
                      original=five, after_backup=later, restore=verified)
        save(self.out / "result.json", result)
        self.screen("06  MEASURED RESULTS  |  UTC",
                    "Snapshot: " + snap, "Failure:  " + failure, "Verified: " + done,
                    f"Recovery time:    {elapsed:.3f} s  |  RTO {RTO} s  |  {rto}",
                    f"Data loss window: {window:.3f} s  |  RPO {RPO} s  |  {rpo}",
                    "Records lost: 2 of 7  |  5 recovered  |  write and read verified")

    def replay(self, folder):
        info = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        self.recover(folder / "backup", info["original"], info["after_backup"])
        print("Restore-only check passed. No failure time is measured in replay mode.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", type=Path, help="restore a recorded run into a new volume")
    args = parser.parse_args()
    lab = Lab()
    try:
        lab.build()
        if args.replay:
            lab.replay(args.replay)
        else:
            lab.experiment()
    finally:
        save(lab.out / "http.json", lab.log)
        lab.close()
    print("PASS  |  Saved", lab.out.relative_to(ROOT))


if __name__ == "__main__":
    main()
