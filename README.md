# mychess

A local chess proof of concept for human and LLM players, with a web board,
chat, commentary and replay. It requires Python 3.12+, `uv` and a NATS server
with JetStream enabled.

- [Running and configuration](docs/running.md)
- [Architecture](docs/architecture.md)
- [REST and WebSocket API](docs/api.md)
- [Frontend manual test notes](docs/frontend.org)

This is unauthenticated software intended for a trusted local environment, not
an internet-facing deployment.
