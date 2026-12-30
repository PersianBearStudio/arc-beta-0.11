# Initiative — the agent picks its own next goal

Owner of this document: الیراکس (product lead). Everyone builds against this contract.

## The decision

The agent stands up a new mission on its own instead of waiting for the user's
message. Two modes, one setting:

| mode | what it may propose | default |
| --- | --- | --- |
| `careful` | unfinished missions, recently failed missions, recurring errors (2+ hits) | ✅ on |
| `open` | everything in `careful`, plus `standing_goals` from config and ambition notes in memory | off |

Nothing irreversible happens without the existing approval broker. The security
policy is not widened and not bypassed: `Risk.CRITICAL` still asks the human.

## Where it plugs in

- `arc/core/decision.py` already knows how to pick exactly one next move
  (`act` / `finish` / `give_up`). It is the thinking half and is **not** rewritten.
- `arc/core/initiative.py` is the new clock + pipeline:
  `propose → score → decide → run once → record → learn`.
- The kernel owns one instance next to `self.scheduler`, started and stopped with it.
- Persistence: SQLite migration **v3**, table `initiatives`.

## Settings (`[initiative]` in `config/arc.toml`)

```toml
[initiative]
enabled = false        # off by default: autonomy is opt-in, never a surprise
mode = "careful"       # careful | open
interval_s = 900       # how often it asks "what is worth doing next?"
max_steps = 6          # steps per single initiative
max_per_day = 8        # hard ceiling per calendar day
quiet_hours = ""       # e.g. "23:00-07:00"
standing_goals = []    # used in open mode only
auto_start = false     # start the loop with the server
```

## API contract (what the UI and the docs read)

`GET /api/initiative`

```json
{
  "enabled": false,
  "mode": "careful",
  "running": false,
  "stats": { "proposed": 0, "started": 0, "completed": 0, "failed": 0, "today": 0 },
  "next_run_at": null,
  "settings": { "interval_s": 900, "max_steps": 6, "max_per_day": 8, "quiet_hours": "" }
}
```

`GET /api/initiative/proposals?limit=50` → `{ "proposals": [InitiativeRow] }`

```json
{
  "id": "ini_...",
  "created_at": 1766500000.0,
  "goal": "finish the interrupted mission: build firouz site",
  "source": "unfinished_mission",
  "rationale": "mission msn_... was interrupted mid-run",
  "status": "proposed",
  "score": 0.72,
  "steps": 0,
  "mission_id": null,
  "decision": { "kind": "act", "tool": "fs_read", "args": {}, "why": "read state first" },
  "error": null
}
```

`POST /api/initiative/toggle` `{"enabled": true}` → same shape as `GET`.
`POST /api/initiative/run` → `{"accepted": true, "initiative_id": "ini_..."}`.
`PATCH /api/initiative/settings` accepts any subset of the settings block.

Events on the WebSocket: `initiative.proposed`, `initiative.decided`,
`initiative.started`, `initiative.finished`.

## Ownership — one file owner each, no overlap

| who | files | delivers |
| --- | --- | --- |
| آرش | `arc/config.py`, `arc/memory/schema.py`, `arc/memory/models.py`, `arc/memory/store.py`, `arc/core/initiative.py`, `arc/core/kernel.py`, `arc/types.py`, `arc/server/routes/initiative.py`, `arc/server/app.py`, `config/arc.toml` | working engine + API + green tests |
| سارا | `desktop/src/views/Initiative.tsx`, `desktop/src/lib/api.ts`, `desktop/src/lib/types.ts`, `desktop/src/styles.css` | a live panel: mode switch, proposal list with score and reason, what it is doing right now |
| کاوه | `tests/test_initiative.py` | prove it: careful mode ignores healthy work, open mode uses goals, daily cap holds, quiet hours hold, CRITICAL still asks, disabled means silent |
| نسیم | `docs/INITIATIVE.md` + `README.md` section | how to turn it on, what it will never do, and how to see its reasoning |

Anyone blocked says exactly where and why, in the channel, instead of guessing.

## Honesty rules for the reports

- No invented pass counts. Paste the real last line of pytest and ruff.
- A panel screenshot or it did not happen.
- If a capability is still missing, name it; do not describe it as done.
