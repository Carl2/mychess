# REST and WebSocket API

The default base is `http://127.0.0.1:8000`. Interactive OpenAPI documentation
is at `/docs` and the schema at `/openapi.json`. There is no authentication;
player names are supplied by callers, not verified identities.

## REST

All paths below start with `/api`. Bodies are JSON; player and text fields
must be nonempty.

| Method and path | Body / query | Result |
|---|---|---|
| `POST /games` | `{"player":"Alice","preset":"10m","increment":0,"side":"white"}` | Create waiting game, HTTP 201. Presets: `3m`, `10m`, `1h`, `unlimited`; increment is seconds; side is creator's `white`, `black` or `random`. Preset and increment default to configured game values; side defaults to white. |
| `GET /games` | Optional `?status=waiting` | Array of games, optionally filtered by exact status. |
| `GET /games/{id}` | — | Current game snapshot. |
| `POST /games/{id}/join` | `{"player":"Bob"}` | Assign second side and start game. |
| `POST /games/{id}/moves` | `{"player":"Alice","move":"e2e4"}` | Validate a UCI or SAN move; returns `{ "move": event, "game": snapshot }`. |
| `POST /games/{id}/resign` | `{"player":"Alice"}` | Finish an active game; returns snapshot. |
| `DELETE /games/{id}` | none | Delete the game and its event history (any status); `204`, or `404` if unknown. No authorization. |
| `POST /games/{id}/chat` | `{"player":"Alice","text":"Hello"}` | Publish chat event, HTTP 201. |
| `POST /games/{id}/comments` | `{"ply":1,"text":"Good move","final":false}` | Publish commentary event, HTTP 201; `final` defaults to false. |
| `GET /games/{id}/replay` | — | Game, `plies`, `chat`, `final_comments`, and latest terminal `status` or null. Each ply has a move and comments; ply 0 represents the starting position. |
| `GET /games/{id}/legal-moves` | — | `{ "fen": ..., "turn": "white", "moves": [{"uci":"e2e4","san":"e4"}, ...] }`. |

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
- `status`: `game_id`, `status`, `result`, `reason`, `ts_ms` (terminal events).
- `error`: `message`; an unknown game closes with code 4404.

Clients do not send moves over WebSocket; use REST. Create/join do not emit
WebSocket events, and the stream is not a guaranteed gap-free snapshot feed.
