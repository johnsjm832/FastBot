"""Exercise the optional WebSocket library locally, using synthetic frames only."""

from datetime import UTC, datetime
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastbot.store import Store
from fastbot.stream import collect

try:
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve
except ImportError:
    serve = None


@unittest.skipIf(serve is None, "optional WebSocket library unavailable")
class LocalTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_kraken_subscription_and_trade_reach_disk(self):
        sample = json.loads(json.loads(Path("fixtures/stream.jsonl").read_text().splitlines()[1])["raw"])
        requests = []

        async def server(socket):
            requests.append(json.loads(await socket.recv()))
            sample["data"][0]["timestamp"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            await socket.send(json.dumps(sample))
            await socket.wait_closed()

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "loopback.sqlite"
            store = Store(database)
            try:
                async with serve(server, "127.0.0.1", 0) as listener:
                    port = listener.sockets[0].getsockname()[1]

                    async def local_connector(endpoint):
                        self.assertEqual(endpoint, "wss://ws.kraken.com/v2")
                        return await connect(f"ws://127.0.0.1:{port}", proxy=None)

                    report = await collect(store, ["kraken"], duration=0.5, connector=local_connector)
            finally:
                store.close()
            self.assertEqual(requests[0]["params"]["channel"], "trade")
            self.assertEqual(report["kraken"]["trade_frames"], 1)
            with sqlite3.connect(database) as db:
                row = db.execute("SELECT trade_id, aggressor_side FROM trades").fetchone()
                self.assertEqual(row, ("6100", "buy"))
