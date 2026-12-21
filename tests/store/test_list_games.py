from nats.js.errors import NoKeysError

from mychess.store.store import Store


class EmptyKV:
    async def keys(self):
        raise NoKeysError


async def test_list_games_empty_bucket():
    store = Store(None, None, EmptyKV(), "MYCHESS")
    assert await store.list_games() == []
