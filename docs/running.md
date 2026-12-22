# Running mychess

## Prerequisites and startup

Install Python 3.14+, `uv`, and NATS Server. Use the existing NATS installation;
JetStream must be enabled. For example, if no NATS server is already running,
start one in a separate terminal with a persistent data directory:

```sh
mkdir -p "$HOME/.local/share/mychess-nats"
nats-server -js -sd "$HOME/.local/share/mychess-nats"
```

If an existing server is running, enable JetStream in its configuration rather
than starting another server on the same port. The app creates its configured
stream and KV bucket on connection; the NATS account must permit these
operations. Keep the NATS data directory to retain games across restarts.

From the project directory:

```sh
uv sync
cp mychess.example.toml mychess.toml
uv run python -m mychess --config mychess.toml
```

Open <http://127.0.0.1:8000/>. Create a game, open it as a different player to
join, or use the watch and replay links. For testing, use separate browser
profiles so the stored player names do not overwrite each other. Tailwind is
loaded from a CDN. See [frontend notes](frontend.org) for a manual checklist.

### Start script

`./start.sh` does the steps above: it reuses a NATS server already listening on
`:4222` (otherwise starts one with JetStream under `~/.local/share/mychess-nats`),
creates `mychess.toml` from the example if missing, and runs the app. Export
`DEEPSEEK_API_KEY` first. Logs go to `.run/`.

```sh
./start.sh                       # NATS + web app
./start.sh llm GAME_ID           # LLM player (black, name DeepSeek) + commentator
./start.sh llm GAME_ID --name Local --profile local --no-comments
```

## Configuration

The app and agents read `--config PATH`, then `MYCHESS_CONFIG`, then
`./mychess.toml`; a missing file uses defaults. The example file lists all
settings. Environment variables `MYCHESS_<SECTION>_<KEY>` override TOML, for
example `MYCHESS_SERVER_PORT=8001`, `MYCHESS_NATS_URL=nats://localhost:4222`,
or `MYCHESS_LLM_PROFILES_LOCAL_BASE_URL=http://localhost:8080/v1`. Profile names
are uppercased and dots/hyphens become underscores. `MYCHESS_LLM_BASE_URL`
and `MYCHESS_LLM_MODEL` override the default `[llm]` profile.

Default listen address is `127.0.0.1:8000`; NATS defaults to
`nats://localhost:4222` and stream `MYCHESS`. `game.first_move_timeout` is in
seconds and applies after joining, even for unlimited games. `commentator.every_nth`
selects commentary plies, and `commentator.profile` selects a named profile.
`commentator.enabled` is parsed but does not start or stop a process: start the
commentator CLI explicitly.

`[tts]` configures spoken commentary. When the **TTS** checkbox is on, the
browser posts each comment to `POST /api/tts`, and the app server forwards it to
the DeepSeek text-to-speech API (`voice_id` `stella` or `tide`) and returns WAV
audio. The key is read by the *app server* from the variable named by
`tts.api_key_env` (default `DEEPSEEK_API_KEY`), so export it in the terminal that
runs `python -m mychess`. If the endpoint fails, the browser falls back to its
built-in `speechSynthesis`. Set `tts.enabled = false` to turn the endpoint off.
Text is limited to 2000 characters per request.

**Security:** no authentication or authorization is implemented. Anyone
who can reach the API can act as any player, send chat and comments, or resign
a game. Do not expose it to untrusted networks; changing `[server].host` to
`0.0.0.0` makes it reachable from other hosts. NATS likewise needs appropriate
network protection. Never put API key values into TOML: `api_key_env` contains
only the environment variable's name.

## LLM providers and agents

### From the browser

Open the **Settings** tab (stored in the browser's localStorage) and choose the
LLM opponent, its player name, the commentary LLM (or Off) and the TTS options.
Then either:

- create a game in the lobby with **Opponent: LLM**; the server starts the
  player, which joins, and the commentator unless commentary is off; or
- open any game and use the agents panel: **Add LLM opponent** while it waits for
  a player, **Restart LLM player** if it stopped, and the commentary start/stop
  button. A running agent shows its latest problem (for example a move retry) and
  a Stop button.

The player and the commentator can use different profiles, for example a local
model playing and DeepSeek commenting. Agents run inside the app process and use
the profiles in `mychess.toml`, so the server needs the profile's key exported
(the Settings list and the API report a profile that lacks it as not ready). A
profile with `api_key_env = ""`, such as `local`, needs no key. Agents stop when
the game ends or is deleted; **restarting the app stops all agents**. The API has
no authentication, so anyone who can reach the server can start agents and use
your API credit; keep it on a trusted network.

The command-line agents below stay available for running agents outside the
server.

The default `[llm]` uses `https://api.deepseek.com/v1`, model
`deepseek-flash`, and reads the key from `DEEPSEEK_API_KEY`. Export the actual
key in every terminal running a DeepSeek agent, for example securely via your
usual secret manager. Confirm the configured model is available for your
provider/account.

`disable_thinking` (default `true` for `[llm]`, `false` for named profiles)
sends `{"thinking": {"type": "disabled"}}`. DeepSeek's default thinking mode can
spend minutes (and all its tokens) reasoning about a chess position and return no
move; with it disabled a move takes about a second. Set it to `false` for
providers that reject the field.

The example `[llm.profiles.local]` uses `http://localhost:8080/v1` and model
`Qwen3.8-27B`. Start your OpenAI-compatible local server separately and set its
actual model identifier and URL in TOML. `api_key_env` may be `""` when the
server needs no key; otherwise export the variable named there. Agent profiles
are independent: named profiles use their own settings, not `[llm]` overrides.
The client appends `/chat/completions` to the configured base URL.

Agents reconnect their WebSocket automatically if the app restarts (they give up
after about two minutes of the server being unreachable, or if the game no longer
exists) and re-read the game state afterwards.

### LLM versus LLM

Start the app and both LLM endpoints first. In a terminal create a waiting game
with the white player's name, then join with the black player's name. This
example uses Python to extract the returned ID; it does not require `jq`:

```sh
GAME_ID=$(curl -fsS http://127.0.0.1:8000/api/games \
  -H 'Content-Type: application/json' \
  -d '{"player":"DeepSeek","preset":"unlimited","side":"white"}' \
  | python -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -fsS "http://127.0.0.1:8000/api/games/$GAME_ID/join" \
  -H 'Content-Type: application/json' -d '{"player":"Local"}'
printf 'Game: %s\n' "$GAME_ID"
```

Use the printed ID in two terminals, replacing `GAME_ID` with the actual ID:

```sh
uv run python -m mychess.agents player --game GAME_ID --name Local --profile local --config mychess.toml
uv run python -m mychess.agents player --game GAME_ID --name DeepSeek --config mychess.toml
```

Start the black player first, then white promptly. The agents check the game on
startup and then react to live move/status events (joining emits an `active`
status event). The default 60-second first-move timeout starts at join, so
increase `[game].first_move_timeout` beforehand if startup or inference takes
longer. Live subscriptions can still miss events; if play stalls, check the
snapshot and restart the appropriate agent. Agents retry invalid LLM moves
every few seconds (up to 10 tries) before giving up quietly; they no longer post a
chat message when they fail.

Optionally start the commentator before moves begin, in another terminal:

```sh
uv run python -m mychess.agents commentator --game GAME_ID --profile local --config mychess.toml
```

Open `http://127.0.0.1:8000/#/watch/GAME_ID` to spectate and
`http://127.0.0.1:8000/#/replay/GAME_ID` for playback. `--api-url` lets an
agent connect to a different reachable API address; it defaults to the
configured server host and port. Use a concrete address instead of `0.0.0.0`
for the client URL.

## Tests

```sh
uv run pytest
```

NATS integration tests use `nats://localhost:4222` and skip if it is not
reachable; they create and remove a test stream and KV bucket. The test stream
subscribes to `game.>`, so it fails with "subjects overlap" if the app's stream
is on the same NATS server; set `MYCHESS_TEST_NATS_URL` to a separate throwaway
server (for example `nats-server -js -p 4223 -sd /tmp/nats-test`).
