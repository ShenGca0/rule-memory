"""A complete local handoff. No network calls or permanent files."""
import importlib.util
import json
import tempfile
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


reader = load("readout")
Turn = load("turn").Turn


def demo():
    with tempfile.TemporaryDirectory() as tmp:
        def reopen():
            return reader.state.Store(tmp, "draft-42", Path(tmp) / "private")

        key, scope = "K1", "save|book|v3"
        received = []
        original = ["第 03 版 · 北岸", "A  B，保留两个空格。"]
        receipt = "demo-03"

        def receive(token):
            received.append((token, list(original)))
            return None  # The receiver has the draft, but its first response was lost.

        store = reopen()
        store.authorize(key, scope)
        store.dispatch(key, scope, receive)
        stale = reader.bridge.Bridge(reopen(), lambda k, s: {"status": "not_submitted"})
        unknown = stale.check(key)
        if unknown["status"] != "unknown" or not unknown["conflict"]:
            raise RuntimeError("unexpected reconciliation")

        def lookup(k, s):
            if (k, s) != (key, scope) or not received:
                return {"status": "unknown"}
            return {"status": "confirmed", "receipt": receipt}

        store = reopen()
        host = reader.bridge.Bridge(store, lookup, allow_text=lambda k: k == key)
        result = host.check(key)
        host.archive.publish(key, scope, result["receipt"], received[0][1])
        store = reopen()
        turn = Turn(store, "只核对已有成果")
        view = reader.bridge.Bridge(store, lookup, allow_text=lambda k: k == key).read(turn)
        saved = reader.inspect_order(reopen(), key, include_original=True)
        repeat = reopen().dispatch(key, scope, receive)
        if (repeat["dispatch"] or len(received) != 1 or saved["lines"] != original
                or view["operations"][key]["verified_lines"] != original):
            raise RuntimeError("unexpected handoff")
        return dict(stale=unknown["status"], status=saved["status"], lines=saved["lines"],
                    received=len(received), repeated=repeat["dispatch"])


if __name__ == "__main__":
    print(json.dumps(demo(), ensure_ascii=False))
