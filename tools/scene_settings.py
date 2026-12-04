#!/usr/bin/env python3
"""The settings every scene tool reads: the committed table, plus the household's own.

`tools/scene-settings.json` is committed and published. A household's one-off pictures
(a real visit, a real evening out) describe that household, so they live in the gitignored
`db/scene-settings.json` and are laid over the committed table here: an entry whose id is
already in the table REPLACES it, a new id is appended. With no such file the answer is
the committed table, byte for byte.

    python3 tools/scene_settings.py             what is laid over, by id
    python3 tools/scene_settings.py --selftest
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMMITTED = HERE / "scene-settings.json"
HOUSEHOLD = HERE.parent / "db" / "scene-settings.json"


def merge(base: list[dict], own: list[dict]) -> list[dict]:
    """`base` with each of `own` laid over it by id; order of `base` kept, new ids last."""
    by_id = {s["id"]: s for s in own}
    if len(by_id) != len(own):
        raise SystemExit(f"{HOUSEHOLD.name}: the same id appears twice")
    out = [by_id.pop(s["id"], s) for s in base]
    return out + list(by_id.values())


def load(committed: Path = COMMITTED, household: Path = HOUSEHOLD) -> list[dict]:
    base = json.loads(committed.read_text(encoding="utf-8"))["settings"]
    if not household.exists():
        return base
    try:
        own = json.loads(household.read_text(encoding="utf-8"))["settings"]
    except (ValueError, KeyError, TypeError) as err:
        # A broken private file must not quietly draw the public picture instead.
        raise SystemExit(f"{household}: not a settings file ({err})") from None
    return merge(base, own)


def selftest() -> None:
    base = [{"id": "a", "v": 1}, {"id": "b", "v": 1}]
    assert merge(base, []) == base
    got = merge(base, [{"id": "b", "v": 2}, {"id": "c", "v": 2}])
    assert [(s["id"], s["v"]) for s in got] == [("a", 1), ("b", 2), ("c", 2)], got
    try:
        merge(base, [{"id": "c"}, {"id": "c"}])
    except SystemExit:
        pass
    else:
        raise AssertionError("a duplicate id was accepted")
    assert load(household=HERE / "no-such-file.json") == json.loads(COMMITTED.read_text())["settings"]
    print("scene_settings selftest: ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        base = {s["id"] for s in json.loads(COMMITTED.read_text())["settings"]}
        own = json.loads(HOUSEHOLD.read_text())["settings"] if HOUSEHOLD.exists() else []
        for s in own:
            print(f"{'replaces' if s['id'] in base else 'adds    '} {s['id']}")
        print(f"{len(load())} settings ({len(own)} from the household's file)")
