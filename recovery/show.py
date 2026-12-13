"""Display the six sections of one saved run, without modifying Docker or the data."""
import argparse
import hashlib
import json
import os
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("number", nargs="?", type=int, choices=range(1, 7))
parser.add_argument("--run", type=Path, default=Path(__file__).parent / "evidence")
args = parser.parse_args()
folder = args.run
data = json.loads((folder / "result.json").read_text(encoding="utf-8"))
log = json.loads((folder / "http.json").read_text(encoding="utf-8"))
blocks = (folder / "screens.txt").read_text(encoding="utf-8").strip().split("\n\n")
digest = hashlib.sha256((folder / "backup/pitwall.bak").read_bytes()).hexdigest()
if len(blocks) != 6 or digest != data["restore"]["verified_sha256"]:
    raise SystemExit("Incomplete evidence or backup checksum mismatch.")

for index in ([args.number] if args.number else range(1, 7)):
    if not args.number and os.name == "nt":
        os.system("cls")
    print(f"PitWall  |  PW 7-8  |  saved Docker run {data['run']}  |  {index}/6")
    print("-" * 75)
    print(blocks[index-1])
    print("-" * 75)
    print(f"Source: {len(log)} HTTP exchanges  |  {data['snapshot_utc'][:10]}  |  UTC")
    if not args.number:
        input("\nEnter: next section" if index < 6 else "\nEnter: finish")
