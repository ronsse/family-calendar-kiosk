#!/usr/bin/env python3
"""THE SCENE CONCEPT — code deals a hand, a text model writes a loose outline of the picture.

    python3 tools/scene_concept.py --selftest             # the deck and the guards, offline
    python3 tools/scene_concept.py --sample 10 --tiny 3   # ten concepts, nothing frozen (~$0.02)
    python3 tools/scene_concept.py --deck                 # what the deck would deal next, free

WHY (2026-11-17). Two runs in a row hung a "mouse-sized" picture, and they were one picture:
the premise table fixed the camera, the crowd ("ants carrying crumbs, a ladybird, a snail") and
the activities ("riding a friendly beetle", "sailing a leaf boat"), so the only thing left to
vary was the place name. The household's ruling: a premise "shouldn't be so rigid"; start from
"loose outlines of the picture ... the kind of high level things that make the picture work",
and let the details follow from that.

So a picture is made in steps, and each step is small:

  1. CODE DEALS THE HAND. Premise, style and camera each come off a deck ordered
     least-recently-used first, so nothing comes round again until everything else has had a
     turn. No model chooses them: a model asked to choose has favourites (cozy-painted and
     eye-level, five times in eight runs), and a deck has none.
  2. A TEXT MODEL WRITES THE CONCEPT (one call, ~$0.002): where it is, the HOOK that makes it
     worth walking over to, four or five things in it, the light. It is told the premise in one
     line (`idea` in tools/scene-premises.json), never the old long brief.
  3. The activity writer fills in what each child does, FROM the concept (scene-week).
  4. Code assembles the prompt and the finder checks the picture, unchanged.

The first picture of a run answers the week. The second is told the weather and nothing else,
so one week's event does not turn up in both.

WHAT IS CODE AND NOT A SENTENCE. The same guards as the director's invented places, reused
rather than restated (`scene_director.problems` / `repair`): no swear word, no person's name,
no likeness (`prompt_guard`), no place or THEME the wall already has. The request itself goes
through `prompt_guard` before it is sent. Every attempt is kept in db/scene-concepts/log/.

A concept is frozen to db/scene-concepts/<run>.json on first success, so a retry reads the file
and "try again" never becomes "try something else".
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import random
import re
import sys
import zlib
from typing import Callable

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import prompt_guard  # noqa: E402
import scene_director  # noqa: E402
import scene_memory  # noqa: E402
from scene_cast import cast_fits  # noqa: E402

PROMPT_VERSION = 1
MODEL = scene_director.MODEL
ATTEMPTS = 3
THINGS = (4, 6)                       # how many things a concept lists
WORDS = {"hook": (6, 45), "light": (3, 40)}
SYSTEM = ("You think up pictures for a family's kitchen wall. Young children walk up to the "
          "picture, find themselves in it and tap themselves. You write a short, loose outline "
          "of one picture; other writers and an illustrator fill in the rest. You answer with "
          "one JSON object and nothing else.")


# ---------------------------------------------------------------- files

def directory() -> pathlib.Path:
    return pathlib.Path(os.environ.get("SCENE_CONCEPT_DIR") or ROOT / "db" / "scene-concepts")


def path_for(run: str, where: pathlib.Path | None = None) -> pathlib.Path:
    return (where or directory()) / f"{run}.json"


def load_frozen(path: pathlib.Path) -> dict | None:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) and isinstance(got.get("pictures"), list) else None


def invented_places(where: pathlib.Path | None = None) -> dict[str, str | None]:
    """id -> theme for every place a concept invented, the way `scene_director.invented_places`
    answers for the director's. scene-week merges the two, or a concept's place could not be
    read back out of a scene id and its theme would be forgotten."""
    out: dict[str, str | None] = {}
    for path in sorted((where or directory()).glob("*.json")):
        for c in (load_frozen(path) or {}).get("pictures", []):
            if isinstance(c, dict) and isinstance(c.get("id"), str):
                out[c["id"]] = c.get("theme")
    return out


# ---------------------------------------------------------------- the deck

def history(director_dir: pathlib.Path | None = None, concept_dir: pathlib.Path | None = None,
            before: str | None = None) -> list[dict]:
    """Every hand already played, oldest first: {run, premise, style, camera}. A run's concept
    file wins over its director file (it is what was drawn). `before` leaves out that run and
    everything after it, so a retry of a run deals the hand it dealt the first time."""
    runs: dict[str, list[dict]] = {}
    for path in sorted((director_dir or scene_director.directory()).glob("*.json")):
        frozen = scene_director.load_frozen(path)
        if frozen:
            runs[path.stem] = [{"premise": d.get("premise"), "style": d.get("style"),
                                "camera": d.get("camera")} for d in scene_director.decisions(frozen)]
    for path in sorted((concept_dir or directory()).glob("*.json")):
        frozen = load_frozen(path)
        if frozen:
            runs[path.stem] = [dict(c.get("hand") or {}) for c in frozen["pictures"]]
    out = []
    for run in sorted(runs):
        if before is not None and run >= before:
            continue
        out += [{"run": run, **h} for h in runs[run]]
    return out


def deck(items: list[str], played: list[str], rng: random.Random) -> list[str]:
    """`items` least-recently-played first. Never played comes before everything, in an order
    the run's seed shuffles; so nothing repeats until every card has had a turn."""
    last = {v: i for i, v in enumerate(played)}
    shuffled = list(items)
    rng.shuffle(shuffled)
    return sorted(shuffled, key=lambda v: last.get(v, -1))


def deal(run: str, *, premises: list[dict], styles: list[dict], compositions: list[dict],
         played: list[dict], n_children: int, pictures: int = 2,
         recent_styles: list[str] = (), force_premise: str | None = None) -> list[dict]:
    """The run's hands: [{premise, style, camera}], one per picture. Deterministic in `run` and
    `played`. Within a run no premise, style or camera is dealt twice while another is left.

    A style must be in the premise's `families`. A camera is the deck's unless the premise sets
    `camera_required` (its LAYOUT depends on the viewpoint: a seek-and-find is seen from above).
    `recent_styles` is the wall's own memory (it also knows pictures the rotation drew) and
    goes to the back of the style deck."""
    rng = random.Random(zlib.crc32(run.encode()))
    fits = [p for p in premises if cast_fits(p, n_children)] or list(premises)
    by_id = {p["id"]: p for p in premises}
    fam = {s["id"]: s.get("family", "illustration") for s in styles}
    cams = [c["id"] for c in compositions if cast_fits(c, n_children)] or \
           [c["id"] for c in compositions]
    p_deck = deck([p["id"] for p in fits], [h.get("premise") for h in played], rng)
    s_deck = deck(list(fam), [h.get("style") for h in played] + list(reversed(recent_styles)), rng)
    c_deck = deck(cams, [h.get("camera") for h in played], rng)
    out: list[dict] = []
    for i in range(pictures):
        taken = {k: {h[k] for h in out} for k in ("premise", "style", "camera")}
        if force_premise and i == 0:
            pid = force_premise
        else:
            pid = next((p for p in p_deck if p not in taken["premise"]), p_deck[0])
        prem = by_id[pid]
        ok = [s for s in s_deck if fam[s] in prem.get("families", [fam[s]])]
        if not ok:
            raise SystemExit(f"concept: no allowed style can draw premise {pid!r}")
        style = next((s for s in ok if s not in taken["style"]), ok[0])
        if prem.get("camera_required") and prem.get("camera"):
            camera = prem["camera"]
        else:
            camera = next((c for c in c_deck if c not in taken["camera"]), c_deck[0])
        out.append({"premise": pid, "style": style, "camera": camera})
    return out


# ---------------------------------------------------------------- the request

def week_lines(brief: list[str], ctx: dict | None, second: bool) -> list[str]:
    """What a picture is told about the week. The first picture reads the whole brief; the
    second only the weather, as clothes and light, so the week's event is not in both."""
    if not second:
        return ["THE WEEK (let it shape the picture if something in it is worth a picture)",
                *brief]
    weather = (ctx or {}).get("weather_line")
    return ["THE WEEK",
            ("Weather: " + weather if weather else "Nothing is known about the weather."),
            "This picture is NOT about anything happening this week. Use the weather only for "
            "the light and for what people wear."]


def build_request(*, hand: dict, premise: dict, style: dict, camera: dict, week: list[str],
                  places: dict, used: dict | None, recent: list[str], favourites: list[str],
                  n: int, reasons: list[str], other: dict | None = None) -> str:
    """`other` is the run's first concept when this is the second: the two hang side by side."""
    tags = ", ".join(k for k in places if k != "pool")
    themes: list[str] = []
    if used:
        order = sorted(used, key=lambda k: (used[k]["last"], k), reverse=True)
        themes = ["THEMES THE WALL ALREADY HAS (the theme, then the pictures that used it):",
                  *[f"  {k}: {', '.join(used[k]['places'])}" for k in order],
                  "A new picture is a new THEME: a different KIND of place, not a new flavour of "
                  "one of these.", ""]
    done = " ".join((premise.get("crowd") or "").replace("{crowd}", "the place").split())
    acts = [a["do"] for a in premise.get("activities") or []][:6]
    before = []
    if done or acts:
        before = ["THIS KIND OF PICTURE HAS BEEN DRAWN BEFORE WITH (do something different):",
                  *([f"  around them: {done}"] if done else []),
                  *([f"  the children: {'; '.join(acts)}"] if acts else []), ""]
    parts = [
        "Think up ONE picture.",
        "",
        "THE HAND YOU HAVE BEEN DEALT (fixed; build the picture on it)",
        f"  Kind of picture: {premise.get('idea') or premise.get('label')}",
        f"  Drawn as: {style.get('label', style['id'])}",
        f"  Seen from: {camera.get('label', camera['id'])}",
        "",
        *week,
        "",
        *themes,
        *before,
        "Recently on the wall, newest first (be nothing like these): "
        + (", ".join(recent) or "nothing yet") + ".",
        *([f"The pictures the children have chosen most, for their taste, not to copy: "
           f"{', '.join(favourites)}."] if favourites else []),
        *([f"The other picture hanging beside this one is: {other['place']} Make this one a "
           "different world."] if other else []),
        "",
        "WHAT TO WRITE",
        f"- The picture is of {n} young children and their dog having a wonderful time "
        "somewhere. You decide WHERE, and what makes it a picture a small child runs over to "
        "look at. Somewhere real or imagined; be bold, and be specific rather than generic.",
        "- `place`: where it is and what is there, 20 to 60 words, plain words a painter could "
        "paint. `hook`: one sentence, the single surprising or delightful thing this picture "
        "has that no other does. `things`: 4 or 5 short phrases, the other people, animals and "
        "objects in it (never the children or their dog). `light`: time of day, weather and "
        "mood, one short sentence.",
        "- Leave what each child is doing to the next writer. Do not describe the children.",
        "- No person's name. Describe rather than name anything from a film, a book or a brand.",
        f"- `id` a short kebab-case name for the place; `theme` what KIND of place it is in one "
        f"or two plain words (zoo, bakery, lighthouse); `tags` the 1 to 3 CLOSEST of: {tags}; "
        "`wardrobe` optional, clothes only, every face left visible.",
        "",
        "Answer exactly this JSON:",
        '{"id": "<short-kebab-id>", "theme": "...", "tags": ["..."], "place": "...", '
        '"hook": "...", "things": ["...", "...", "...", "..."], "light": "...", '
        '"wardrobe": "... or omit"}',
    ]
    if reasons:
        parts += ["", "Your previous answer was refused because:", *[f"- {r}" for r in reasons],
                  "Answer again, fixing exactly those."]
    return "\n".join(parts)


# ---------------------------------------------------------------- the guards

def _as_director(answer: dict, hand: dict) -> dict:
    """The answer in the shape the director's guards read, so they are reused, not restated."""
    things = answer.get("things")
    new = {"id": answer.get("id"), "theme": answer.get("theme"), "tags": answer.get("tags"),
           "setting": answer.get("place"),
           "crowd": ", ".join(t.strip() for t in things if isinstance(t, str))
           if isinstance(things, list) else None}
    if answer.get("wardrobe"):
        new["wardrobe"] = answer["wardrobe"]
    return {"setting": None, "new_setting": new, "style": hand["style"],
            "camera": hand["camera"], "premise": hand["premise"], "why": "concept"}


def _reword(reason: str) -> str:
    return (reason.replace("new_setting.setting", "place").replace("new_setting.crowd", "things")
            .replace("new_setting.", ""))


def check(answer, *, hand: dict, premises: list[dict], styles: list[dict],
          compositions: list[dict], places: dict, names: list[str], recent: list[str],
          themes: dict | None, rng: random.Random) -> tuple[dict | None, list[str], list[str]]:
    """(concept, repairs, reasons). `concept` is the mended answer when `reasons` is empty."""
    if not isinstance(answer, dict):
        return None, [], ["the answer was not a JSON object"]
    shaped = _as_director(answer, hand)
    repairs = scene_director.repair(shaped, compositions=compositions, places=places, rng=rng,
                                    names=names)
    reasons = scene_director.problems(
        shaped, settings=[], styles=styles, compositions=compositions, premises=premises,
        places=places, recent_styles=[], names=names, recent_settings_=recent, themes=themes)
    things = answer.get("things")
    if not (isinstance(things, list) and all(isinstance(t, str) and t.strip() for t in things)
            and THINGS[0] - 1 <= len(things) <= THINGS[1]):
        reasons.append("things must be a list of 4 or 5 short phrases")
    for label, (lo, hi) in WORDS.items():
        reasons += scene_director.text_problems(label, answer.get(label), lo=lo, hi=hi, names=names)
    if reasons:
        return None, repairs, [_reword(r) for r in reasons]
    new = shaped["new_setting"]
    squeeze = lambda t: " ".join(t.split())  # noqa: E731
    concept = {"hand": dict(hand), "id": new["id"], "theme": new.get("theme"),
               "tags": list(new["tags"]), "place": squeeze(answer["place"]),
               "hook": squeeze(answer["hook"]), "things": [squeeze(t) for t in things],
               "light": squeeze(answer["light"])}
    if new.get("wardrobe"):
        concept["wardrobe"] = squeeze(new["wardrobe"])
    return concept, repairs, []


def to_decision(concept: dict) -> dict:
    """The concept as a director decision, so `scene-week.plan()` draws it the way it draws an
    invented place. The light joins the place (it is part of where you are); the things are
    the crowd. `dog` is None: drawn by seed until the detail writer chooses for him."""
    setting = {"id": concept["id"], "season": [],
               "setting": concept["place"].rstrip(". ") + ". " + concept["light"],
               "crowd": ", ".join(t.rstrip(". ") for t in concept["things"]) + ".",
               "tags": list(concept["tags"]), "invented": True}
    if concept.get("theme"):
        setting["theme"] = concept["theme"]
    if concept.get("wardrobe"):
        setting["wardrobe"] = concept["wardrobe"]
    hand = concept["hand"]
    return {"setting": setting, "style": hand["style"], "camera": hand["camera"],
            "premise": hand["premise"], "why": concept["hook"], "dog": None, "concept": concept}


# ---------------------------------------------------------------- asking

def fal_writer(prompt: str, purpose: str) -> str:
    import fal_api  # noqa: E402  (imported here so the selftest and dry runs need no key)
    return fal_api.text(prompt, purpose, model=MODEL, system_prompt=SYSTEM)


def write_one(run: str, index: int, *, hand: dict, premises: list[dict], styles: list[dict],
              compositions: list[dict], places: dict, brief: list[str], ctx: dict | None,
              themes: dict | None, recent: list[str], favourites: list[str], names: list[str],
              n_children: int, allow_names: bool, other: dict | None = None,
              ask: Callable[[str, str], str] | None = None, where: pathlib.Path | None = None,
              dry: bool = False, log=sys.stderr) -> dict | None:
    """One picture's concept, or None (the reason is on `log`; the caller falls back)."""
    premise = next(p for p in premises if p["id"] == hand["premise"])
    style = next(s for s in styles if s["id"] == hand["style"])
    camera = next(c for c in compositions if c["id"] == hand["camera"])
    rng = random.Random(zlib.crc32(f"{run}/{index}".encode()))
    ask = ask or fal_writer
    reasons: list[str] = []
    for attempt in range(1, ATTEMPTS + 1):
        request = build_request(
            hand=hand, premise=premise, style=style, camera=camera,
            week=week_lines(brief, ctx, second=index > 0), places=places,
            used=(themes or {}).get("used"), recent=recent, favourites=favourites,
            n=n_children, reasons=reasons, other=other)
        guard = prompt_guard.check(request)
        if guard.findings or (guard.advisories and not allow_names):
            why = "; ".join(w for _, w in list(guard.findings) + list(guard.advisories))
            print(f"concept: the request failed prompt_guard ({why}); not sent", file=log)
            scene_director.record(run, {"picture": index + 1, "attempt": attempt,
                                        "outcome": "not sent", "reasons": [why]}, where, log)
            return None
        try:
            raw = ask(request, f"scene concept {run} #{index + 1} (try {attempt})")
        except (SystemExit, OSError, ValueError, KeyError) as err:
            print(f"concept: could not be reached ({err})", file=log)
            scene_director.record(run, {"picture": index + 1, "attempt": attempt,
                                        "outcome": "unreachable", "reasons": [str(err)]}, where, log)
            return None
        answer = scene_director.parse_answer(raw)
        concept, repairs, reasons = check(
            answer, hand=hand, premises=premises, styles=styles, compositions=compositions,
            places=places, names=names, recent=recent, themes=themes, rng=rng) \
            if answer is not None else (None, [], ["the answer was not JSON"])
        for note in repairs:
            print(f"concept: mended — {note}", file=log)
        scene_director.record(run, {
            "picture": index + 1, "attempt": attempt, "outcome": "refused" if reasons else "taken",
            "dry": dry, "model": MODEL, "prompt_version": PROMPT_VERSION, "hand": hand,
            "request": request, "raw": raw, "answer": answer, "repairs": repairs,
            "reasons": reasons}, where, log)
        if concept is not None:
            concept["attempts"] = attempt
            return concept
        for r in reasons:
            print(f"concept: refused — {r}", file=log)
    print(f"concept: no usable concept for picture {index + 1} in {ATTEMPTS} tries", file=log)
    return None


def decide(run: str, *, premises: list[dict], styles: list[dict], compositions: list[dict],
           places: dict, brief: list[str], ctx: dict | None, themes: dict | None,
           recent: list[str], favourites: list[str], names: list[str], n_children: int,
           allow_names: bool, pictures: int = 2, recent_styles: list[str] = (),
           played: list[dict] | None = None, ask: Callable[[str, str], str] | None = None,
           where: pathlib.Path | None = None, freeze: bool = True, log=sys.stderr) -> dict | None:
    """The run's concepts, `{"run", "pictures": [concept, ...]}`, frozen on first success. None
    means no concept could be written for some picture: nothing is frozen and the caller uses
    what it used before (the director, then the rotation), and asks again next run."""
    path = path_for(run, where)
    frozen = load_frozen(path)
    if frozen is not None:
        return frozen
    if played is None:
        played = history(concept_dir=where, before=run)
    hands = deal(run, premises=premises, styles=styles, compositions=compositions, played=played,
                 n_children=n_children, pictures=pictures, recent_styles=recent_styles)
    got: list[dict] = []
    for i, hand in enumerate(hands):
        # The second picture may not land in the first one's theme either.
        seen = themes
        if themes and got:
            mine = scene_director.setting_themes(to_decision(got[0])["setting"], themes["table"])
            seen = {"table": themes["table"], "used": {
                **themes["used"], **{k: {"last": run, "places": [got[0]["id"]]} for k in mine}}}
        one = write_one(run, i, hand=hand, premises=premises, styles=styles,
                        compositions=compositions, places=places, brief=brief, ctx=ctx,
                        themes=seen, recent=recent + [c["id"] for c in got],
                        favourites=favourites, names=names, n_children=n_children,
                        allow_names=allow_names, other=got[0] if got else None, ask=ask,
                        where=where, dry=not freeze, log=log)
        if one is None:
            return None
        got.append(one)
    out = {"run": run, "source": "concept", "pictures": got, "model": MODEL,
           "prompt_version": PROMPT_VERSION,
           "decided_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if freeze:
        path.parent.mkdir(parents=True, exist_ok=True)
        scene_director._freeze(path, out)
    return out


# ---------------------------------------------------------------- the household's tables

def tables() -> dict:
    """The household's allowed premises, styles and cameras, read the way scene-week reads them."""
    import household_config
    import scene_activities
    import scene_cast
    cfg = household_config.load_or_defaults()["scenes"]

    def rows(name: str, key: str) -> list[dict]:
        got = json.loads((HERE / f"scene-{name}.json").read_text())[name]
        allow = cfg.get(key)
        return [r for r in got if allow is None or r["id"] in allow]
    try:
        n = len(scene_cast.load_cast()["children"])
    except SystemExit:
        n = 3
    return {"cfg": cfg, "premises": rows("premises", "premises"), "styles": rows("styles", "styles"),
            "compositions": json.loads((HERE / "scene-compositions.json").read_text())["compositions"],
            "places": scene_activities.load().get("places") or {}, "n": n}


def favourites_from_wall(limit: int = 6) -> list[str]:
    """The setting names of the pictures that were up longest, from the wall's own replay of
    `scene_decision`. Empty on any failure: taste is a nudge, never a reason to have no picture."""
    import subprocess
    try:
        out = subprocess.run(
            ["docker", "exec", scene_memory.CONTAINER, "node", "--experimental-strip-types",
             "stacks/wall/entry/provision.ts", "--db", "/data/wall.db", "--scenes"],
            capture_output=True, text=True, timeout=60, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    names, on = [], False
    for line in out.splitlines():
        if line.startswith("longest up"):
            on = True
            continue
        if on:
            m = re.match(r"\s+(\S+)\s+[\d.]+ days", line)
            if not m:
                break
            name = re.sub(r"^\d{4}w\d+b?-", "", m.group(1))
            name = re.sub(r"-(?:nb2|nbp|gpt25|gpt)$", "", name)
            if name != "backdrop" and name not in names:
                names.append(name)
    return names[:limit]


# ---------------------------------------------------------------- command line

def show(concept: dict, t: dict, out=sys.stdout) -> None:
    hand = concept["hand"]
    label = {p["id"]: p["label"] for p in t["premises"]}
    print(f"  kind   : {label.get(hand['premise'], hand['premise'])}   style: {hand['style']}   "
          f"camera: {hand['camera']}", file=out)
    print(f"  place  : [{concept['id']} / {concept.get('theme')}] {concept['place']}", file=out)
    print(f"  hook   : {concept['hook']}", file=out)
    print(f"  things : {'; '.join(concept['things'])}", file=out)
    print(f"  light  : {concept['light']}", file=out)
    if concept.get("wardrobe"):
        print(f"  wear   : {concept['wardrobe']}", file=out)


def sample(count: int, tiny: int, out_path: str | None) -> int:
    """Concepts for `count` pictures, nothing frozen. Each pair is dealt like a real run (first
    answers the week, second the weather only); `tiny` of them are forced to mouse-sized."""
    import scene_context
    import scene_guests
    t = tables()
    monday, part = scene_context.run_for_today()
    ctx, _ = scene_context.context_for(monday, part=part)
    share = bool(t["cfg"].get("shareTitles"))
    brief = scene_director.brief_lines(ctx, [], None, share)
    try:
        names = [n for m in scene_guests.matchers(scene_guests.load()) for n in m["names"]]
    except SystemExit:
        names = []
    try:
        hist = scene_memory.wall_history()
    except Exception as err:  # noqa: BLE001  (a sample without the wall is still a sample)
        print(f"sample: the wall could not be read ({err}); no themes, no recents", file=sys.stderr)
        hist = []
    declared = {**scene_director.invented_places(), **invented_places()}
    settings = json.loads((HERE / "scene-settings.json").read_text())["settings"]
    known = [s["id"] for s in settings] + list(declared)
    table = scene_memory.load_themes()
    used = dict(scene_memory.used_themes(hist, known, table, monday, declared))
    recent = scene_memory.recent_settings(scene_memory.styled(hist), known)
    favourites = favourites_from_wall()
    played = history()
    where = pathlib.Path(out_path).parent / "concept-sample-log" if out_path else None
    got: list[dict] = []
    for i in range(count):
        run = f"sample-{i // 2 + 1}"
        if i % 2 == 0:
            force = "tiny" if i // 2 < tiny else None
            hands = deal(run, premises=t["premises"], styles=t["styles"],
                         compositions=t["compositions"], played=played, n_children=t["n"],
                         force_premise=force)
            first = None
        hand = hands[i % 2]
        one = write_one(run, i % 2, hand=hand, premises=t["premises"], styles=t["styles"],
                        compositions=t["compositions"], places=t["places"], brief=brief, ctx=ctx,
                        themes={"table": table, "used": used}, recent=recent + [c["id"] for c in got],
                        favourites=favourites, names=names, n_children=t["n"], allow_names=share,
                        other=first, where=where, dry=True)
        played.append({"run": run, **hand})
        print(f"\n#{i + 1}  ({'answers the week' if i % 2 == 0 else 'weather only'})")
        if one is None:
            print("  (no concept)")
            continue
        if i % 2 == 0:
            first = one
        got.append(one)
        for k in scene_director.setting_themes(to_decision(one)["setting"], table):
            used[k] = {"last": monday.isoformat(), "places": [one["id"]]}
        show(one, t)
    if out_path:
        pathlib.Path(out_path).write_text(json.dumps(got, indent=2, ensure_ascii=False) + "\n")
    tries = sum(c["attempts"] for c in got)
    print(f"\n{len(got)} of {count} concepts; {tries} text calls taken"
          f" (see the fal ledger for the total, refused tries included)")
    return 0


CHECKS = 0


def selftest() -> None:
    import io
    import tempfile
    failures: list[str] = []

    def ok(what: str, cond: bool) -> None:
        global CHECKS
        CHECKS += 1
        print(("PASS " if cond else "FAIL ") + what)
        if not cond:
            failures.append(what)

    fams = ["illustration", "render", "anime"]
    prems = [{"id": "plain", "label": "plain", "idea": "an ordinary day", "families": fams},
             {"id": "tiny", "label": "Mouse-sized", "idea": "the children are mouse-sized",
              "families": fams, "camera": "low-angle",
              "crowd": "ants carrying crumbs; far above, {crowd}",
              "activities": [{"do": "riding a beetle", "family": "ride"}]},
             {"id": "busy", "label": "Seek and find", "idea": "a crowd", "families": fams,
              "camera": "high-angle", "camera_required": True, "cast": [3]},
             {"id": "paint", "label": "Painting", "idea": "painting it", "families": ["illustration"]}]
    styles = [{"id": "house", "family": "illustration"}, {"id": "crayon", "family": "illustration"},
              {"id": "clay", "family": "render"}, {"id": "anime", "family": "anime"}]
    cams = [{"id": "eye-level", "label": "eye level"}, {"id": "high-angle", "label": "from above"},
            {"id": "low-angle", "label": "from the ground"},
            {"id": "layered", "label": "three depths", "cast": [3]}]
    places = {"forest": "", "indoor": "", "town": "", "meadow": "", "pool": ""}
    common = dict(premises=prems, styles=styles, compositions=cams, n_children=3)

    # --- the deck
    played: list[dict] = []
    seen: list[str] = []
    for i in range(4):
        hands = deal(f"2026-W{50 + i}", played=played, pictures=1, **common)
        seen.append(hands[0]["premise"])
        played += [{"run": f"2026-W{50 + i}", **h} for h in hands]
    ok("four runs of one picture deal four different premises", sorted(seen) == sorted(
        p["id"] for p in prems))
    nxt = deal("2026-W54", played=played, pictures=1, **common)[0]
    ok("the fifth is the one played longest ago", nxt["premise"] == seen[0])
    pair = deal("2026-W60", played=[], **common)
    ok("a run's two pictures differ on every axis",
       all(pair[0][k] != pair[1][k] for k in ("premise", "style", "camera")))
    ok("the same run deals the same hands", pair == deal("2026-W60", played=[], **common))
    many = [deal(f"r{i}", played=[], **common) for i in range(40)]
    fam = {s["id"]: s["family"] for s in styles}
    ok("a style is always in its premise's families", all(
        fam[h["style"]] in next(p for p in prems if p["id"] == h["premise"])["families"]
        for hs in many for h in hs))
    ok("a required camera is kept, a suggested one is not",
       all(h["camera"] == "high-angle" for hs in many for h in hs if h["premise"] == "busy")
       and any(h["camera"] != "low-angle" for hs in many for h in hs if h["premise"] == "tiny"))
    two = [deal(f"r{i}", played=[], **{**common, "n_children": 2}) for i in range(40)]
    ok("a premise or camera written for three is not dealt to two",
       not any(h["premise"] == "busy" or h["camera"] == "layered" for hs in two for h in hs))
    back = deal("2026-W61", played=[], pictures=1, recent_styles=["house", "crayon", "clay"],
                **{**common, "premises": [prems[0]]})[0]
    ok("a style the wall showed recently goes to the back", back["style"] == "anime")
    ok("a forced premise is dealt first", deal("x", played=[], force_premise="tiny",
                                               **common)[0]["premise"] == "tiny")

    # --- the request
    hand = {"premise": "tiny", "style": "clay", "camera": "eye-level"}
    ctx = {"weather_line": "a cold, bright week", "props_line": "a birthday cake",
           "hints": ["a pirate ship"]}
    brief = ["Weather: a cold, bright week", "The family asked for: a pirate ship"]

    def req(index: int, **kw) -> str:
        return build_request(hand=hand, premise=prems[1], style=styles[2], camera=cams[0],
                             week=week_lines(brief, ctx, second=index > 0), places=places,
                             used=kw.get("used"), recent=["zoo-path"], favourites=["night-camp"],
                             n=3, reasons=kw.get("reasons", []), other=kw.get("other"))
    first, second = req(0), req(1)
    ok("the first picture reads the week", "pirate ship" in first)
    ok("the second reads the weather and nothing else",
       "cold, bright" in second and "pirate" not in second and "birthday" not in second)
    ok("the premise is its one-line idea and its old lists are 'done before'",
       "mouse-sized" in first and "do something different" in first and "riding a beetle" in first)
    ok("pool is not offered as a tag", "pool" not in first.split("CLOSEST of:")[1].split(";")[0])
    ok("the request passes prompt_guard", not prompt_guard.check(first).findings)
    ok("refusals are quoted back", "fixing exactly those" in req(0, reasons=["x"]))

    # --- the guards
    good = {"id": "clock-tower-attic", "theme": "clock tower", "tags": ["indoor", "castle"],
            "place": "the dusty attic of a great clock tower, giant brass gears turning slowly "
                     "overhead, a round glass clock face glowing with the town far below",
            "hook": "The children are small enough to ride the clock's second hand like a "
                    "merry-go-round.",
            "things": ["a family of mice with a tiny tea table", "a sleepy owl on a beam",
                       "a pendulum as big as a boat", "cobwebs strung with dew like lanterns"],
            "light": "Late afternoon, gold light through the clock face, cosy."}
    table = {"days": 120, "by_word": {scene_memory.stem(w): "books" for w in ("library", "book")},
             "ignore": set(), "places": {}}
    kw = dict(hand=hand, premises=prems, styles=styles, compositions=cams, places=places,
              names=["Marigold"], recent=["zoo-path"], themes={"table": table, "used": {}},
              rng=random.Random(1))
    concept, repairs, reasons = check(json.loads(json.dumps(good)), **kw)
    ok("a good concept is taken", concept is not None and not reasons)
    ok("an unlisted tag is mended, not refused", concept["tags"] == ["indoor"] and bool(repairs))
    d = to_decision(concept)
    ok("a concept becomes an invented setting the pipeline can draw",
       d["setting"]["invented"] and d["setting"]["season"] == [] and d["premise"] == "tiny"
       and "gold light" in d["setting"]["setting"] and "sleepy owl" in d["setting"]["crowd"]
       and d["dog"] is None and d["setting"]["theme"] == "clock tower")

    def refused(change: dict, **over) -> list[str]:
        return check({**json.loads(json.dumps(good)), **change}, **{**kw, **over})[2]
    ok("a person's name is refused", any("name" in r for r in refused(
        {"hook": "Marigold rides the second hand of the clock like a merry-go-round."})))
    ok("a swear word is refused", any("swear" in r for r in refused(
        {"place": good["place"] + " and a damn big bell"})))
    ok("a recent place is refused", bool(refused({"id": "zoo-path"})))
    ok("a bad id is refused", bool(refused({"id": "Clock Tower!"})))
    ok("two things are not a picture", bool(refused({"things": ["a mouse", "an owl"]})))
    ok("a missing hook is refused", bool(refused({"hook": ""})))
    used = {"books": {"last": "2026-11-01", "places": ["library"]}}
    ok("a theme the wall has is refused", any("theme" in r for r in refused(
        {"id": "cloud-library", "theme": "library"}, themes={"table": table, "used": used})))
    ok("reasons speak the writer's own keys", not any("new_setting" in r for r in refused(
        {"place": "short", "things": ["x"]})))

    # --- deciding, freezing, replaying
    with tempfile.TemporaryDirectory() as tmp:
        where = pathlib.Path(tmp)
        calls: list[str] = []
        answers = [{**good, "hook": ""}, good,
                   {**good, "id": "glass-greenhouse", "theme": "greenhouse",
                    "place": good["place"].replace("attic", "greenhouse")}]

        def fake(prompt: str, purpose: str) -> str:
            calls.append(prompt)
            return "```json\n" + json.dumps(answers[len(calls) - 1]) + "\n```"
        base = dict(premises=prems, styles=styles, compositions=cams, places=places, brief=brief,
                    ctx=ctx, themes={"table": table, "used": {}}, recent=[], favourites=[],
                    names=[], n_children=3, allow_names=False, played=[], where=where,
                    log=io.StringIO())
        got = decide("2026-W70", ask=fake, **base)
        ok("a refused first try is asked again and the run gets two concepts",
           got is not None and len(got["pictures"]) == 2 and len(calls) == 3
           and "fixing exactly those" in calls[1])
        ok("the second request names the first picture and not the week",
           "hanging beside" in calls[2] and "pirate" not in calls[2])
        ok("the second place cannot be the first", got["pictures"][0]["id"] != got["pictures"][1]["id"])
        again = decide("2026-W70", ask=lambda *_: (_ for _ in ()).throw(AssertionError), **base)
        ok("a frozen run is read back and nobody is asked", again == got)
        ok("its places are remembered with their themes",
           invented_places(where) == {"clock-tower-attic": "clock tower",
                                      "glass-greenhouse": "greenhouse"})
        ok("its hands are in the deck's memory",
           [h["premise"] for h in history(director_dir=where / "none", concept_dir=where)]
           == [c["hand"]["premise"] for c in got["pictures"]])
        ok("a retry of a run does not count its own hands",
           history(director_dir=where / "none", concept_dir=where, before="2026-W70") == [])
        ok("every attempt is in the log",
           len((where / "log" / "2026-W70.jsonl").read_text().splitlines()) == 3)
        none = decide("2026-W71", ask=lambda *_: "not json", **base)
        ok("three bad answers is no concept, and nothing is frozen",
           none is None and not path_for("2026-W71", where).exists())
        dry = decide("2026-W72", ask=lambda *_: json.dumps(good), freeze=False,
                     **{**base, "premises": [prems[0]], "themes": None})
        ok("a dry run decides without freezing", dry is None or not path_for("2026-W72", where).exists())

    # --- the real tables
    real = json.loads((HERE / "scene-premises.json").read_text())["premises"]
    comp = {c["id"] for c in json.loads((HERE / "scene-compositions.json").read_text())["compositions"]}
    ok("every premise has a one-line idea", all(
        isinstance(p.get("idea"), str) and 5 <= len(p["idea"].split()) <= 40 for p in real))
    ok("a required camera is a real camera", all(
        p.get("camera") in comp for p in real if p.get("camera_required")))
    ok("no idea names a child token (ideas are read by a model, not filled)",
       not any("{" in p["idea"] for p in real))
    if failures:
        raise SystemExit(f"\n{len(failures)} of {CHECKS} checks FAILED")
    print(f"\n{CHECKS} checks hold — the deck has no favourites and a concept is guarded in code")


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        selftest()
        return 0
    if "--deck" in argv:
        t = tables()
        import scene_context
        monday, part = scene_context.run_for_today()
        run = scene_context.run_name(monday, part)
        for i, h in enumerate(deal(run, premises=t["premises"], styles=t["styles"],
                                   compositions=t["compositions"], played=history(before=run),
                                   n_children=t["n"])):
            print(f"{run} picture {i + 1}: premise {h['premise']}, style {h['style']}, "
                  f"camera {h['camera']}")
        return 0
    if "--sample" in argv:
        def arg(flag: str, default: str | None) -> str | None:
            return argv[argv.index(flag) + 1] if flag in argv else default
        return sample(int(arg("--sample", "10")), int(arg("--tiny", "0")), arg("--out", None))
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
