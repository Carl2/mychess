# Architecture

This describes the current implementation; the approved design is in
[`plan.org`](plan.org). The app is a proof of concept and some details differ
from the design.

## Components (structure diagram)

The browser uses plain HTML, JavaScript and CSS, a Unicode-piece grid, and
Tailwind from a CDN. FastAPI serves it and accepts game actions over REST. A
WebSocket forwards live events to browsers and agents. Playback obtains moves,
comments and chat from REST. The browser has an off-by-default speech toggle that
plays audio from `POST /api/tts` (a server-side proxy to the DeepSeek TTS API),
falling back to `speechSynthesis`.

The game service uses python-chess to validate moves and detect automatic game
endings. It persists events with NATS JetStream and game snapshots with NATS KV.
A background watcher checks clocks and first-move deadlines. The independent
LLM player and commentator processes use REST and WebSocket, and contact an
OpenAI-compatible chat-completions provider. No agent starts automatically.

## Storage

The configured stream (default `MYCHESS`) subscribes to `game.>`. For game ID
`<id>` the service publishes:

- `game.<id>.moves`: move **and terminal status** events.
- `game.<id>.chat`: player chat events.
- `game.<id>.comment`: commentary events, including final summaries.

Replay reads all these subjects in stream order. The API groups moves and
non-final comments by ply; chat, final comments and the latest terminal status
are separate. Create and join update KV but do not publish events.

KV bucket `<stream>_GAMES` uses the game ID as its key. Each value contains a
game snapshot, including status, players, FEN, UCI move history, clock fields,
and the last move-subject sequence. Its KV revision is used for optimistic
updates. Clock deadlines are calculated from the stored turn start and
remaining time, not stored as separate keys. The service reads game state from
KV; it does not reconstruct the snapshot from replay on startup.

## Lifecycle (state diagram)

Creating a game moves it from setup to waiting, with the creator's chosen
side, or an unresolved random side. Joining assigns both sides and moves it to
active; white's clock starts then. Legal moves keep it active, switching the
clock and adding increment. Automatic checkmate/draw outcomes, resignation, or
clock timeout finish it. A game with no first move is aborted after the
configured first-move timeout, including an unlimited game. Unlimited means no
clock flag, not an exemption from that separate timeout.

## Move flow (sequence diagram)

The player posts a move to REST; the service loads the KV snapshot, checks the
active game, turn, UCI/SAN legality and clock, then builds the updated game and
move event. It publishes to the moves subject with an expected-last-subject
sequence and updates the snapshot with the previous KV revision. On a terminal
move it also publishes a status event. The WebSocket gateway subscribes to the
game's NATS subjects and pushes new events to connected clients.

Event publication and the KV update are separate operations, not a transaction;
the expected sequence and KV revision detect conflicts but cannot make both
writes atomic. WebSocket is live-only and does not send an initial snapshot or
replay. Fetch the game/replay separately and handle reconnection in clients.

## Commentary

The commentator generates text asynchronously for selected move plies. A newer
move cancels unfinished commentary, even if the new ply is skipped by the
`every_nth` setting. A terminal status triggers a final summary. This is
best-effort: the commentator must be running and connected to receive events.
