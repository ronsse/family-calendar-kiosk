#!/usr/bin/env python3
"""What the wall has already shown, so the week's style does not repeat it.

THE BUG (2026-10-04). The style was a pure function of the week number and the setting's place
in the list. That rotates nicely through a year of timer runs and knows nothing about the wall:
week 40's harvest market and week 41's Halloween book fair, both chosen by a person, landed on
the same index and both came out CLAYMATION, back to back. The wall had recorded the style of
every picture it was ever offered (`scene.style_id`, written by `provision.ts --add-scene
--style`) and nothing read it. The signature bug once more: the information existed, and an
input with no reader looks exactly like an input that does not matter.

THE RULE. The rotation still proposes; this module disposes. A style used by any of the
RECENT_STYLES most recent pictures — approved, or still a candidate waiting on the panel — is
stepped past, in the rotation's own order, until one is free. If every allowed style is recent
(a premise that permits only two families can get there) the rotation's choice stands and the
caller says so.

THE EXCEPTION. A scene that is ALREADY in the catalog keeps its style. The timer retries an
error, and a Tuesday re-run must not buy a different picture from Sunday's because Sunday's own
candidate is now one of the "recent" ones. So the scene's own rows are excluded from what it
avoids, and their style is reused outright.

THEMES (2026-11-12). Style and setting memory both compare NAMES, and a name is not an idea:
`big-library`, `book-fair` and `halloween-book-fair` are three settings and one picture, and
eleven of the wall's fifty were it. The household's words: "if I'm paying for a new picture, I
want it to be an actual new picture, not something with a slightly different flavor than
before." So every picture also has a THEME — the kind of place, in a word or two — and a theme
the wall has had inside the window (`tools/scene-themes.json`, 120 days) is taken: the director
is refused it and the rotation steps past it. A catalog setting's theme is read off its id, a
director's invented place carries the theme the director gave it, and a table of word groups
makes "bookshop", "library" and "story" one theme. What a group does not list matches only
itself — the director is TOLD the themes and asked for a different kind of place, and code
catches the ones it can name. The window runs from the last time a picture was drawn or chosen
on the panel, and counts retired pictures too: somebody paid for those as well.

`python3 tools/scene_memory.py` prints what the wall would make the next scene avoid.
`--selftest` checks the rules against hand-built rows (no wall needed).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys

CONTAINER = os.environ.get("WALL_CONTAINER", "family-calendar-wall")
# Three distinct styles is "the last few weeks" on a wall that offers two candidates a week, and
# leaves eight of eleven styles free — enough that a premise restricted to one family still has
# somewhere to go.
RECENT_STYLES = 3
# Six settings is three runs of two pictures: the last week and a half of the wall.
RECENT_SETTINGS = 6

THEMES_FILE = pathlib.Path(__file__).with_name("scene-themes.json")

SCENES_JS = r"""
const {DatabaseSync} = require("node:sqlite");
const db = new DatabaseSync("/data/wall.db", {readOnly: true});
console.log(JSON.stringify(db.prepare(`
  select id, state, style_id, coalesce(decided_at_utc, created_at_utc) as at
  from scene order by at desc`).all()));
"""


def styled(rows: list[dict]) -> list[dict]:
    """The rows style and setting memory read: not retired, and drawn in a known style."""
    return [r for r in rows if r.get("state") != "retired" and r.get("style_id") is not None]


def wall_scenes() -> list[dict]:
    """Every non-retired scene with a known style, most recent first."""
    return styled(wall_history())


def wall_history() -> list[dict]:
    """EVERY scene the wall has been given, most recent first — retired ones and the unstyled
    baseline included, which is what theme memory reads. Read-only, in the container, over
    stdin — the same route `scene_context` uses for calendar counts."""
    got = subprocess.run(
        ["docker", "exec", "-i", CONTAINER, "node", "--no-warnings", "-"],
        input=SCENES_JS, capture_output=True, text=True, timeout=30, check=False,
    )
    if got.returncode != 0:
        tail = (got.stderr or got.stdout).strip().splitlines()[-1:] or [f"exit {got.returncode}"]
        raise RuntimeError(tail[0])
    return json.loads(got.stdout.strip().splitlines()[-1])


def belongs(scene_id: str, base_id: str, suffixes: set[str]) -> bool:
    """Is `scene_id` this scene, or one of its candidates (`<base>-gpt`, `<base>-nb2` …)?
    Exact suffixes, never a bare prefix: `2026w41-halloween-book-fair` is a prefix of
    `2026w41-halloween-book-fair-eye-level-gpt`, which is a different picture."""
    if scene_id == base_id:
        return True
    head, _, tail = scene_id.rpartition("-")
    return head == base_id and tail in suffixes


def recent_styles(rows: list[dict], base_id: str, suffixes: set[str],
                  limit: int = RECENT_STYLES) -> list[str]:
    seen: list[str] = []
    for row in rows:
        if belongs(row["id"], base_id, suffixes) or row["style_id"] in seen:
            continue
        seen.append(row["style_id"])
        if len(seen) == limit:
            break
    return seen


def recent_settings(rows: list[dict], known: list[str], limit: int = RECENT_SETTINGS) -> list[str]:
    """The settings of the wall's most recent pictures, newest first, from their ids
    (`2026w43b-big-library-gpt` → big-library). Longest catalog id that the remainder starts
    with; an invented setting is whatever is left after the model suffix.

    Here rather than in the director since 2026-10-28, because the ROTATION needs it too: the
    fallback was week arithmetic and could hand back the library the wall showed on Sunday."""
    out: list[str] = []
    for row in rows:
        name = setting_name(row.get("id", ""), known)
        if name and name not in out:
            out.append(name)
        if len(out) == limit:
            break
    return out


def setting_name(scene_id: str, known: list[str]) -> str:
    """`2026w43b-big-library-gpt` -> big-library. `known` is every setting id there is a record
    of (the catalog, and the director's invented places), longest match first, so a premise or
    a forced style after the name is not taken for part of it."""
    rest = re.sub(r"^\d{4}w\d{2}b?-", "", scene_id)
    hit = max((k for k in known if rest == k or rest.startswith(k + "-")), key=len, default=None)
    return hit or re.sub(r"-(?:gpt25|gpt|nb2|nbpro|flux)$", "", rest)


# ---- themes ---------------------------------------------------------------------------------

def stem(word: str) -> str:
    """Plural off, nothing cleverer: books -> book, stories -> story, glass stays."""
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _words(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z]+", text.lower())]


def load_themes(path: pathlib.Path = THEMES_FILE) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    by_word: dict[str, str] = {}
    for theme, words in data["groups"].items():
        for w in [theme, *words]:
            if by_word.setdefault(stem(w), theme) != theme:
                raise SystemExit(f"{path.name}: {w!r} is in two groups "
                                 f"({by_word[stem(w)]!r} and {theme!r})")
    return {"days": int(data["days"]), "by_word": by_word,
            "ignore": {stem(w) for w in data["ignore"]}, "places": dict(data.get("places") or {})}


def theme_label(name: str, table: dict, declared: dict | None = None) -> str | None:
    """A setting's theme in words: the table's override, else the theme the director gave an
    invented place, else its id. None is an occasion, which has no theme to use up."""
    if name in table["places"]:
        return table["places"][name]
    return (declared or {}).get(name) or name.replace("-", " ")


def theme_keys(label: str | None, table: dict) -> set[str]:
    """What a theme is compared by. A word from a group makes it that group ("night market",
    "farmers' market" -> market); otherwise it is itself, less the words that say nothing."""
    if not label:
        return set()
    words = _words(label)
    groups = {table["by_word"][w] for w in words if w in table["by_word"]}
    if groups or not words:
        return groups
    return {"-".join([w for w in words if w not in table["ignore"]] or words)}


def text_themes(text: str, table: dict) -> set[str]:
    """The groups a DESCRIPTION belongs to: two different words of one group. One is furniture
    (a shelf of books in a cabin); two is what the place is."""
    hits: dict[str, set[str]] = {}
    for w in set(_words(text)):
        if w in table["by_word"]:
            hits.setdefault(table["by_word"][w], set()).add(w)
    return {g for g, ws in hits.items() if len(ws) >= 2}


def used_themes(rows: list[dict], known: list[str], table: dict, today: dt.date,
                declared: dict | None = None) -> dict[str, dict]:
    """theme key -> {"places": [setting, ...], "last": "YYYY-MM-DD"} for every picture inside
    the window. `rows` is `wall_history()` less the run's own pictures; a row with no date
    counts, because the safe mistake here is the two-tenths-of-a-cent one."""
    floor = (today - dt.timedelta(days=table["days"])).isoformat()
    out: dict[str, dict] = {}
    for row in rows:
        at = (row.get("at") or "")[:10]
        if at and at < floor:
            continue
        name = setting_name(row.get("id", ""), known)
        for key in theme_keys(theme_label(name, table, declared), table):
            slot = out.setdefault(key, {"places": [], "last": at})
            if name not in slot["places"]:
                slot["places"].append(name)
            slot["last"] = max(slot["last"], at)
    return out


def clashes(keys: set[str], used: dict[str, dict]) -> list[str]:
    return sorted(k for k in keys if k in used)


def step_past(keys_by_id: dict[str, set[str]], used: dict[str, dict]) -> tuple[list[str], str]:
    """For the ROTATION, which can only choose from the catalog: the ids to step past because
    their theme is taken, and a note when that could not be honoured. When every candidate's
    theme is taken the one used LONGEST AGO is let through — a picture every run is the older
    promise — and the note says so, because that picture is a repeat and somebody paid for it."""
    last = {i: max((used[k]["last"] for k in clashes(keys, used)), default=None)
            for i, keys in keys_by_id.items()}
    taken = [i for i, at in last.items() if at is not None]
    if not taken or len(taken) < len(last):
        return taken, ""
    oldest = min(last.values())
    freed = sorted(i for i in taken if last[i] == oldest)
    return ([i for i in taken if i not in freed],
            f"every place in season is a theme the wall has had; taking the one longest ago "
            f"({', '.join(freed)}, last up {oldest or 'undated'})")


def themes_line(used: dict[str, dict]) -> str:
    """`books (big-library, book-fair); market (harvest-market)` — newest theme first."""
    order = sorted(used, key=lambda k: (used[k]["last"], k), reverse=True)
    return "; ".join(f"{k} ({', '.join(used[k]['places'])})" for k in order)


def own_style(rows: list[dict], base_id: str, suffixes: set[str]) -> str | None:
    return next((r["style_id"] for r in rows if belongs(r["id"], base_id, suffixes)), None)


def settle(proposed: dict, pool: list[dict], rows: list[dict], base_id: str,
           suffixes: set[str], extra_avoid: list[str] = ()) -> tuple[dict, str]:
    """(style, one line saying why). `pool` is the styles allowed here, in rotation order.
    `extra_avoid` is a style this run has already given its OTHER picture (2026-10-28: the two
    candidates of a run are two different pictures, and the same style twice reads as one)."""
    by_id = {s["id"]: s for s in pool}
    mine = own_style(rows, base_id, suffixes)
    if mine in by_id:
        return by_id[mine], f"already drawn in {mine} — kept, so a re-run is the same picture"
    avoid = list(extra_avoid) + [s for s in recent_styles(rows, base_id, suffixes)
                                 if s not in extra_avoid]
    start = next((i for i, s in enumerate(pool) if s["id"] == proposed["id"]), 0)
    for step in range(len(pool)):
        cand = pool[(start + step) % len(pool)]
        if cand["id"] not in avoid:
            if step == 0:
                return cand, f"rotation's pick; recent on the wall: {', '.join(avoid) or 'none'}"
            return cand, (f"rotation said {proposed['id']}, recently on the wall "
                          f"({', '.join(avoid)}) — stepped to {cand['id']}")
    return proposed, f"EVERY allowed style is recent ({', '.join(avoid)}); kept the rotation's pick"


def selftest() -> None:
    pool = [{"id": x} for x in ("house", "anime", "soft-3d", "claymation", "paper-diorama", "low-poly")]
    sfx = {"gpt", "nb2"}

    def row(i, s):
        return {"id": i, "style_id": s, "state": "approved", "at": ""}

    # The 2026-10-04 case: the wall's last picture is claymation and the rotation says claymation.
    rows = [row("2026w40-harvest-market-nb2", "claymation"), row("2026w40-harvest-market-gpt", "claymation"),
            row("2026w39-alpine-lake-anime-layered-depth", "anime")]
    got, why = settle({"id": "claymation"}, pool, rows, "2026w41-halloween-book-fair", sfx)
    assert got["id"] == "paper-diorama", (got, why)
    # Steps past every recent style, in rotation order, wrapping round.
    rows2 = rows + [row("x-gpt", "low-poly"), row("y", "house")]
    got, _ = settle({"id": "low-poly"}, pool, [row("a", "low-poly"), row("b", "house"), row("c", "anime")],
                    "z", sfx)
    assert got["id"] == "soft-3d", got
    # A scene already in the catalog keeps its style, even though that style is now "recent".
    mine = [row("2026w41-book-fair-gpt", "soft-3d")] + rows
    got, why = settle({"id": "soft-3d"}, pool, mine, "2026w41-book-fair", sfx)
    assert got["id"] == "soft-3d" and "kept" in why, (got, why)
    # ...but a DIFFERENT scene sharing its prefix does not count as it.
    got, _ = settle({"id": "soft-3d"}, pool, [row("2026w41-book-fair-eye-level-gpt", "soft-3d")],
                    "2026w41-book-fair", sfx)
    assert got["id"] == "claymation", got
    # Only RECENT_STYLES distinct styles are avoided, not the whole history.
    assert recent_styles(rows2, "q", sfx) == ["claymation", "anime", "low-poly"]
    # A pool that is entirely recent keeps the rotation's pick rather than failing the week.
    got, why = settle({"id": "anime"}, [{"id": "anime"}], rows, "q", sfx)
    assert got["id"] == "anime" and "EVERY" in why, why
    # The run's other picture is avoided as well as the wall's recent ones.
    got, _ = settle({"id": "paper-diorama"}, pool, rows, "q", sfx, extra_avoid=["paper-diorama"])
    assert got["id"] == "low-poly", got
    # Setting recency, from ids: a forced style's suffix and the model's are not the setting.
    assert recent_settings([{"id": "2026w43b-book-fair-cozy-painted-gpt"}, {"id": "2026w43-ski-mountain-nb2"},
                            {"id": "2026w42-book-fair-gpt"}], ["book-fair", "big-library"]) \
        == ["book-fair", "ski-mountain"]

    # THEMES. The report: a library, a book fair and a bookshop are one picture.
    table = load_themes()
    today = dt.date(2026, 11, 12)

    def keys(name, declared=None):
        return theme_keys(theme_label(name, table, declared), table)

    assert keys("big-library") == keys("book-fair") == keys("halloween-book-fair") == {"books"}
    assert keys("harvest-market") == keys("lantern-night-market") == keys("rainy-market-street") \
        == {"market"}
    assert keys("night-camp") == {"camping"} and not keys("night-camp") & keys("lantern-night-market")
    assert keys("autumn-forest") == keys("lamppost-wood") == {"forest"}
    assert keys("summer-fair") == {"funfair"} and keys("dragon-shore") == {"dragon"}
    # No group: the theme is itself, less the words that say nothing; all of them ignored is
    # still a theme.
    assert keys("welcome-gate") == {"welcome-gate"} and keys("snowy-hill") == {"snowy-hill"}
    assert keys("ice-palace") != keys("ice-cream-parlour")
    # An occasion has no theme to use up.
    assert keys("birthday-party") == set() and keys("backdrop") == set()
    # An invented place is known by the theme its director gave it, whatever its id says.
    assert keys("paper-nook", {"paper-nook": "a bookshop"}) == {"books"}
    assert keys("paper-nook") == {"paper-nook"}
    # A description: one word of a group is furniture, two is the place.
    assert text_themes("a log cabin with a shelf of books by the fire", table) == set()
    assert text_themes("tall shelves of books and a reading corner under a skylight", table) == {"books"}
    known = ["big-library", "book-fair", "harvest-market", "zoo-path"]
    hist = [{"id": "2026w46-big-library-gpt", "at": "2026-11-12T03:26:44.654Z"},
            {"id": "2026w45b-zoo-path-busy-town-nb2", "at": "2026-11-08T09:00:00.000Z"},
            {"id": "2026w41-book-fair-gpt", "at": "2026-10-08T09:00:00.000Z", "state": "retired"},
            {"id": "2026w20-harvest-market-gpt", "at": "2026-05-12T09:00:00.000Z"},
            {"id": "backdrop", "at": "2026-11-01T09:00:00.000Z"}]
    used = used_themes(hist, known, table, today)
    # A premise after an invented name is not part of the name; a retired picture still counts;
    # a picture older than the window has given its theme back.
    assert set(used) == {"books", "zoo"}, used
    assert used["books"] == {"places": ["big-library", "book-fair"], "last": "2026-11-12"}
    assert clashes(keys("halloween-book-fair"), used) == ["books"]
    assert not clashes(keys("harvest-market"), used)
    assert themes_line(used) == "books (big-library, book-fair); zoo (zoo-path)"
    assert styled(hist + [{"id": "x", "state": "approved", "style_id": "anime"}]) \
        == [{"id": "x", "state": "approved", "style_id": "anime"}]
    seen = {"books": {"places": ["big-library"], "last": "2026-11-12"},
            "forest": {"places": ["autumn-forest"], "last": "2026-10-31"}}
    assert step_past({"big-library": {"books"}, "snowy-hill": {"snowy-hill"}}, seen) == (["big-library"], "")
    assert step_past({"snowy-hill": {"snowy-hill"}, "birthday-party": set()}, seen) == ([], "")
    past, why = step_past({"big-library": {"books"}, "book-fair": {"books"},
                           "autumn-forest": {"forest"}, "lamppost-wood": {"forest"}}, seen)
    assert past == ["big-library", "book-fair"] and "autumn-forest, lamppost-wood" in why \
        and "2026-10-31" in why, (past, why)
    assert step_past({}, seen) == ([], "")
    print("scene_memory selftest: ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        import scene_director  # the invented places and the themes their director gave them
        history = wall_history()
        rows = styled(history)
        invented = scene_director.invented_places()
        settings = json.loads(THEMES_FILE.with_name("scene-settings.json").read_text())["settings"]
        known = [s["id"] for s in settings] + list(invented)
        print("recent styles  :", ", ".join(recent_styles(rows, "", set())) or "none")
        print("recent settings:", ", ".join(recent_settings(rows, known)) or "none")
        table = load_themes()
        used = used_themes(history, known, table, dt.date.today(), invented)
        print(f"themes taken   : {len(used)} in the last {table['days']} days")
        for key in sorted(used, key=lambda k: (used[k]["last"], k), reverse=True):
            print(f"  {used[key]['last']}  {key:<18} {', '.join(used[key]['places'])}")
