# REST and WebSocket API

The default base is `http://127.0.0.1:8000`. Interactive OpenAPI documentation
is at `/docs` and the schema at `/openapi.json`. There is no authentication;
player names are supplied by callers, not verified identities.

## REST

All paths below start with `/api`. Bodies are JSON; player and text fields
must be nonempty.

| Method and path | Body / query | Result |
|---|---|---|
| `POST /games` | `{"player":"Alice","preset":"10m","increment":0,"side":"white","llm":{"profile":"","name":""}}` | Create waiting game, HTTP 201. Presets: `3m`, `10m`, `1h`, `unlimited`; increment is seconds; side is creator's `white`, `black` or `random`. Preset and increment default to configured game values; side defaults to white. Optional `llm` also starts an in-process LLM player that joins the game (see Agents); an unknown profile is 404, a missing API key 503, and a name equal to `player` 400, all before the game is created. |
| `GET /games` | Optional `?status=waiting` | Array of games, optionally filtered by exact status. Each game also has `agents`, the list of its agents (see Agents). |
| `GET /games/{id}` | — | Current game snapshot. |
| `POST /games/{id}/join` | `{"player":"Bob"}` | Assign second side and start game. |
| `POST /games/{id}/moves` | `{"player":"Alice","move":"e2e4"}` | Validate a UCI or SAN move; returns `{ "move": event, "game": snapshot }`. |
| `POST /games/{id}/resign` | `{"player":"Alice"}` | Finish an active game; returns snapshot. |
| `DELETE /games/{id}` | none | Delete the game and its event history (any status); `204`, or `404` if unknown. No authorization. |
| `POST /games/{id}/chat` | `{"player":"Alice","text":"Hello"}` | Publish chat event, HTTP 201. |
| `POST /games/{id}/comments` | `{"ply":1,"text":"Good move","final":false}` | Publish commentary event, HTTP 201; `final` defaults to false. |
| `GET /games/{id}/replay` | — | Game, `plies`, `chat`, `final_comments`, and latest terminal `status` or null. Each ply has a move and comments; ply 0 represents the starting position. |
| `GET /games/{id}/legal-moves` | — | `{ "fen": ..., "turn": "white", "moves": [{"uci":"e2e4","san":"e4"}, ...] }`. |

### Agents

LLM players and commentators run inside the server process, not as separate
programs. They connect to the server's own REST/WebSocket API, so they behave
like any other client. A game can have at most one `player` and one
`commentator` agent running. Agents stop by themselves when the game ends (the
commentator posts its final summary first), when the game is deleted, and when
the server shuts down. They do not survive a server restart.

| Method and path | Body / query | Result |
|---|---|---|
| `GET /llm-profiles` | — | `[{"name":"","model":"...","ready":true}]`; `""` is the default `[llm]` profile. `ready` is false if the profile's `api_key_env` is set but not exported on the server. Keys and URLs are never returned. |
| `GET /games/{id}/agents` | — | Array of `{"role","profile","name","state","error"}`. `state` is `running`, `stopped` or `failed`; `error` is the latest problem (for example a failed move retry) or empty. |
| `POST /games/{id}/agents` | `{"role":"player","profile":"","name":""}` | Start an agent, HTTP 201. `role` is `player` or `commentator`. `name` defaults to the profile name, then the model. 404 unknown game or profile; 503 profile key missing on server; 409 game over or that role already running; 400 name problems (in a waiting game the name must not already be a seat; in an active game it must be a seat, which resumes a stopped player). |
| `DELETE /games/{id}/agents/{role}` | none | Stop the agent and return it; 404 if there is none. |

The API is unauthenticated: anyone who can reach the server can start agents
and spend the configured API credit. At most one player and one commentator per
game limits the damage; use a firewall or proxy if the server is reachable
beyond a trusted network.

Snapshots include `id`, `config`, `status`, `white`, `black`, `fen`, `ply`,
`clock`, `result`, `reason`, `creator`, `start_fen` and UCI `moves`. A clock
includes `white_ms`, `black_ms`, `increment_ms`, `turn`, `since_ms`, `running`
and the current side's computed `remaining_ms`; unlimited values are null.

Expected service failures return JSON `detail`: unknown game is 404,
optimistic concurrency conflict is 409, other game errors are 400. Invalid
request shapes are 422. Unexpected infrastructure errors can be 500.

## WebSocket

Connect to `ws://127.0.0.1:8000/ws/games/{id}` for **new** events; it does not
replay old events. Read the current snapshot and replay separately. The server
sends JSON objects with `type`:

- `move`: `game_id`, `ply`, `uci`, `san`, `fen`, `ts_ms`.
- `chat`: `game_id`, `author`, `text`, `ts_ms`.
- `comment`: `game_id`, `ply`, `text`, `final`, `ts_ms`.
- `status`: `game_id`, `status`, `result`, `reason`, `ts_ms` (`active` on join, and terminal events).
- `error`: `message`; an unknown game closes with code 4404.

Clients do not send moves over WebSocket; use REST. Creating a game emits no
WebSocket event; joining emits a `status` event with `active`. The stream is
not a guaranteed gap-free snapshot feed.
