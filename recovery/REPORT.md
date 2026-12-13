# PitWall | SaaS data backup and recovery

Samsonov V.G. · N4251c · Cloud Computing · 13 December 2026

[Run the experiment or restore the submitted backup](README.md) · [HTTP log](evidence/http.json) · [Saved console output](evidence/screens.txt) · [Timing and volumes](evidence/result.json)

**Five of seven strategies were recovered.** The two later drafts were lost. The service accepted and returned a new strategy 4.336 seconds after the simulated failure began.

## Practical Work 7. Create a backup

PitWall stores tenants, API key hashes and race strategies together in SQLite at `/app/data/pitwall.db` on a Docker volume. The service has no separate user files. I used Blue Velocity Racing (tenant B) because its Pro plan permits ten records.

I created five distinct strategies through `POST /strategies` and approved Monaco with `PATCH /strategies/1`. A read transaction fixed the snapshot at **20:38:11.816 UTC**. With the API still running and test writes paused, SQLite's online backup API produced a standalone database. The script checked SQLite integrity and saved [pitwall.bak](evidence/backup/pitwall.bak) and its [checksum](evidence/backup/snapshot.json) in a host folder outside the working volume. Export finished at 20:38:12.139. I then added Interlagos and Imola.

Selected API output, ordered by ID for comparison. Each row shows the circuit, starting tyres, pit lap, next tyres and status. Request numbers refer to the [31 recorded exchanges](evidence/http.json).

```text
#13  GET /strategies   200   before failure
1  Monaco       Medium  20  Hard    Approved
2  Suzuka       Soft    14  Medium  Draft
3  Monza        Medium  23  Hard    Draft
4  Spa          Hard    26  Medium  Draft
5  Silverstone  Soft    16  Hard    Draft
6  Interlagos   Medium  24  Soft    Draft
7  Imola        Hard    28  Medium  Draft
```

## Practical Work 8. Recover after a failure

At **20:38:12.182 UTC**, I stopped the work instance and started the same image on an empty volume. The same key still identified tenant B. I stopped this instance and restored the host backup into a third, clean volume. The backup and restored file had identical SHA-256 hashes before startup.

```text
#16      GET /strategies       200  []
#17–23   GET /strategies/1–7   404  {"detail":"Strategy not found."} for each ID

#26  GET /strategies   200   after restore, before any new write
1  Monaco       Medium  20  Hard    Approved
2  Suzuka       Soft    14  Medium  Draft
3  Monza        Medium  23  Hard    Draft
4  Spa          Hard    26  Medium  Draft
5  Silverstone  Soft    16  Hard    Draft

#27  GET  /strategies/6  404  {"detail":"Strategy not found."}
#28  GET  /strategies/7  404  {"detail":"Strategy not found."}
#29  POST /strategies    201  6  Zandvoort  Soft  18  Medium  Draft
#30  GET  /strategies/6  200  6  Zandvoort  Soft  18  Medium  Draft
```

The five objects in responses 10 and 26 matched in all eight fields, including both timestamps. Only those five existed at the snapshot. The restored sequence also ended at 5, so SQLite assigned ID 6 to Zandvoort. Both 404 checks preceded the new write. The final list contained six records, with neither Interlagos nor Imola present.

## Timing and objectives

For this local planning service I chose a one-minute recovery target so teams could resume work during a short pre-race briefing. A five-minute loss target limits how much recent planning they may need to repeat. The clock stopped at **20:38:16.518 UTC**, when the new GET matched the POST. It includes the stop, empty-store demonstration, clean restore, startup and API checks.

| Measure | Calculation on 13 December 2026 (UTC) | Result | Proposed maximum | Outcome |
| --- | --- | ---: | ---: | --- |
| Recovery time | 20:38:16.518 minus 20:38:12.182 | 4.336 s | RTO 60 s | Met |
| Potential data loss window | 20:38:12.182 minus 20:38:11.816 | 0.366 s | RPO 300 s | Met |

**Actual loss was two records.** Both writes fell inside a fraction of a second. RPO measures elapsed time, so meeting it does not guarantee zero lost writes. Taking successful snapshots every minute instead of every five minutes reduces the gap between recovery points from 300 to 60 seconds. To meet the target continuously, monitor the age of the latest usable backup and allow for export time and failed runs. This single local test measures one recovery, not an ongoing backup schedule.
