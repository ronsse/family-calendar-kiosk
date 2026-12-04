#!/usr/bin/env python3
"""THE SCENE DIRECTOR — a text model reads the coming week and chooses the picture.

    python3 tools/scene_director.py --selftest      # the guardrails, driven offline

Until 2026-10-18 the week chose its picture by arithmetic: setting = week mod the in-season
list, style and camera offset from it. That repeats itself on purpose and it cannot see
anything. A book fair on the calendar drew a forest unless a person typed `--setting`; a
headline table (tools/scene-headlines.json, now deleted) matched "ski" and "birthday" to fixed
settings, and the household's verdict on it was that a list of keywords is not judgement: a
ski trip need not be a snowy hill, and those were only ever examples.

So scene-week asks a text model ONCE per run (~$0.002) with the run's brief — weather,
holidays, calendar, `scene:` notes, who is visiting — and the household's allowed catalog,
and it answers with a setting (or a new one it describes), a style, a camera and a premise.

WHAT IS RANDOM AND WHAT IS NOT. The CHOICE is meant to vary: a quiet week gets a shortlist
drawn with `random.SystemRandom`, so two quiet weeks do not land on the same place. The
PICTURE, once chosen, is not: the decision is frozen to db/scene-director/<run>.json, and a
retry at 03:00 or on Monday reads the file, so "try again" never becomes "try something else".
The seed, the prompt digest and `--reuse-if-same` downstream are unchanged.

WHAT IT MAY NOT DO, and every one of these is code, not a sentence in the request:
  - choose an id the household did not allow, a swimwear setting (an adult's choice only,
    CLAUDE.md), or a place or style the wall showed in its last few pictures;
  - choose or invent a place whose THEME the wall has had in the last few months — a bookshop
    after a library after a book fair (2026-11-12, `scene_memory` and tools/scene-themes.json);
  - describe a new setting containing a person's name or a swear word;
  - send its request at all when prompt_guard finds a likeness, or a roster name while the
    household has not set `scenes.shareTitles` (titles are opt-in; counts are the default).
That list was three times as long until 2026-11-12. Signs, banners, lettering, quotations,
photographs, swimming, hoods and helmets, tight word counts and a closed tag list were all
refusals, and on 2026-11-08 and 2026-11-11 they threw away every answer the director gave
("signs", "banners", "photos", a tag outside the list), so both runs fell back to the rotation
and the wall got a harvest market and a library it had already had. The household's ruling:
"curse words should not make it into kids pictures but otherwise I don't care … my kids live in
the real world not a padded room." What is not worth a refusal is MENDED instead (`repair`: an
unlisted tag, an unknown camera, a missing reason).

An answer that breaks a rule is refused with the reasons quoted back, and asked for again, up
to ATTEMPTS times. After that, or when the model cannot be reached, the run falls back to the
rotation, which is what ran before this existed.

EVERY ATTEMPT IS KEPT. db/scene-director/log/<run>.jsonl holds the request, the raw answer,
what was mended and why it was refused, one line per attempt, so the rules can be tuned from
what the director actually said rather than from a one-line reason in the journal:

    python3 tools/scene_director.py --log            # the latest run, readable
    python3 tools/scene_director.py --log 2026-W47b
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import random
import re
import sys
from typing import Callable

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import prompt_guard  # noqa: E402
import scene_memory  # noqa: E402

PROMPT_VERSION = 6   # 6 (2026-11-12): themes — the wall's are listed, a new place names its own
                     # 5 (2026-11-12): looser — any place real or imagined, closest tags, no word bans
                     # 4 (2026-10-28): invent at least every other run; TWO different pictures
                     # 3 (2026-10-28): manual settings leave the list; a recent setting is refused
                     # 2 (2026-10-18): the dog's mood is the director's to choose too
MODEL = "google/gemini-2.5-flash"
RECENT_SETTINGS = scene_memory.RECENT_SETTINGS
SHORTLIST = 3
ATTEMPTS = 4         # was 2 until 2026-11-12; an attempt is ~$0.002 and a fallback is a repeat
ID_RE = re.compile(r"^[a-z][a-z0-9-]{2,32}$")

SYSTEM = ("You are the art director for a picture that hangs on a family's kitchen wall for a "
          "few days. Three young children find themselves in it and tap themselves, so it must "
          "be a clear, happy scene. You answer with one JSON object and nothing else.")

# The one thing never in a setting the director writes (the household's ruling, 2026-11-12).
# Whole words, case-insensitive. Until then this list also held signs, banners, labels, letters,
# words, text, posters, titles, photos, "realistic" and swimming.
PROFANITY = re.compile(
    r"\b(?:fuck\w*|motherfuck\w*|shit\w*|bullshit|bitch\w*|bastards?|cunts?|"
    r"(?:ass|arse)holes?|jackass(?:es)?|dumbass(?:es)?|dickheads?|cocksuckers?|piss\w*|"
    r"(?:god)?damn\w*|crap(?:py)?|sluts?|whores?|wank\w*|twats?)\b", re.IGNORECASE)

# Word counts are a sanity bound, not a style rule: (fewest, most) per field.
WORDS = {"setting": (8, 120), "crowd": (4, 100), "wardrobe": (2, 60)}

# A place that fits no listed tag and whose words name none: indoors if it reads as a room.
INSIDE = re.compile(r"\b(?:inside|indoors?|room|hall|museum|library|workshop|kitchen|"
                    r"theat(?:re|er)|aquarium|greenhouse)\b", re.IGNORECASE)
FACE_GEAR = re.compile(r"\b(?:hoods?|masks?|helmets?|visors?|balaclavas?)\b", re.IGNORECASE)
# A theme is the KIND of place in a word or four: "zoo", "bakery", "hot air balloons".
THEME_RE = re.compile(r"^[A-Za-z][A-Za-z' -]{1,39}$")


def directory() -> pathlib.Path:
    # SCENE_DIRECTOR_DIR lets a test keep the household's frozen decisions out of its run.
    env = os.environ.get("SCENE_DIRECTOR_DIR")
    return pathlib.Path(env) if env else ROOT / "db" / "scene-director"


def path_for(run: str, where: pathlib.Path | None = None) -> pathlib.Path:
    return (where or directory()) / f"{run}.json"


def load_frozen(path: pathlib.Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def invented_places(where: pathlib.Path | None = None) -> dict[str, str | None]:
    """Every place a director has invented, read back from the frozen decisions: id -> the
    theme it was given (None before 2026-11-12, when a place had no theme but its name). This
    is how a later run knows `paper-nook` was a bookshop."""
    out: dict[str, str | None] = {}
    for path in sorted((where or directory()).glob("*.json")):
        try:
            frozen = load_frozen(path) or {}
        except ValueError:
            continue
        for d in decisions(frozen):
            place = d.get("setting") if isinstance(d, dict) else None
            if isinstance(place, dict) and place.get("invented") and place.get("id"):
                out[place["id"]] = place.get("theme")
    return out


def setting_themes(setting: dict, table: dict) -> set[str]:
    """What a setting entry is compared by. A catalog place has the theme its id (or the
    table) gives it. An invented one is held to everything it says about itself: the theme the
    director named, its id, and a description that reads as one of the table's groups."""
    if not setting.get("invented"):
        return scene_memory.theme_keys(scene_memory.theme_label(setting["id"], table), table)
    said = setting.get("setting") if isinstance(setting.get("setting"), str) else ""
    return (scene_memory.theme_keys(setting.get("theme"), table)
            | scene_memory.theme_keys(str(setting.get("id") or "").replace("-", " "), table)
            | scene_memory.text_themes(said, table))


def _freeze(path: pathlib.Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def record(run: str, entry: dict, where: pathlib.Path | None = None, log=sys.stderr) -> None:
    """Append one line to the run's attempt log, db/scene-director/log/<run>.jsonl.

    Until 2026-11-12 a refused answer left one line in the journal — the reason, never the
    answer — so nobody could say which tag the director had tried or what place it had in mind.
    Never raises: a full disk must not cost the run its picture."""
    try:
        path = (where or directory()) / "log" / f"{run}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "run": run, **entry}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError as err:
        print(f"director: could not write the attempt log ({err})", file=log)


def show_log(run: str | None = None, where: pathlib.Path | None = None) -> int:
    """Print a run's attempts the way a person tunes from them: each idea, then its fate."""
    logs = sorted(((where or directory()) / "log").glob("*.jsonl"), key=lambda q: q.stat().st_mtime)
    path = next((q for q in logs if q.stem == run), None) if run else (logs[-1] if logs else None)
    if path is None:
        print("no attempt log" + (f" for {run}" if run else " yet"))
        return 1
    for raw in path.read_text(encoding="utf-8").splitlines():
        e = json.loads(raw)
        head = f"{e['at']}  {e['run']}" + ("  (dry run)" if e.get("dry") else "")
        if "attempt" not in e:
            print(f"{head}  => {e.get('outcome')}"
                  + (f": {', '.join(e['settings'])}" if e.get("settings") else ""))
            continue
        print(f"{head}  attempt {e['attempt']}: {e['outcome'].upper()}")
        answer = e.get("answer")
        ones = (answer.get("pictures") if isinstance(answer, dict) and "pictures" in answer
                else [answer] if isinstance(answer, dict) else [])
        for i, one in enumerate(o for o in ones or [] if isinstance(o, dict)):
            new = one.get("new_setting")
            place = (f"NEW {new.get('id')} {new.get('tags')}: {new.get('setting')}"
                     if isinstance(new, dict) else f"listed {one.get('setting')}")
            print(f"    picture {i + 1}: {place}")
            if isinstance(new, dict):
                print(f"               crowd: {new.get('crowd')}")
                if new.get("wardrobe"):
                    print(f"               wardrobe: {new['wardrobe']}")
            print(f"               style {one.get('style')}, camera {one.get('camera')}, "
                  f"premise {one.get('premise')}, dog {one.get('dog')} — {one.get('why')}")
        if not ones:
            print(f"    raw: {(e.get('raw') or '')[:300]!r}")
        for n in e.get("repairs") or []:
            print(f"    mended : {n}")
        for r in e.get("reasons") or []:
            print(f"    refused: {r}")
    return 0


# The wall's recent settings. It lived here until the rotation needed it too (2026-10-28).
recent_settings = scene_memory.recent_settings


def _day(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return d.strftime("%a %d %b").replace(" 0", " ")


def brief_lines(ctx: dict | None, guests: list[dict], cast: dict | None,
                share_titles: bool) -> list[str]:
    """The week as the director reads it. Titles and visitor descriptions only when shared."""
    if not ctx:
        return ["Nothing is known about this week (no calendar, no weather)."]
    lines = [f"The picture is up from {_day(ctx['from'])} to {_day(ctx['to'])}."
             if ctx.get("from") else f"The week of {ctx.get('monday')}."]
    if ctx.get("weather_line"):
        lines.append("Weather: " + ctx["weather_line"])
    for h in ctx.get("holidays") or []:
        lines.append("Holiday: " + h)
    # A holiday or the first snow is the week to INVENT for, not to reach for the nearest row
    # (docs/scene-variety-plan.md D): the catalog's own Halloween pictures are `manual` now.
    if ctx.get("holidays"):
        lines.append("Invent a place for the holiday rather than reusing a listed setting.")
    month = int((ctx.get("from") or ctx.get("monday") or "2000-01")[5:7])
    if (ctx.get("weather") or {}).get("precip") == "snow" and month in (9, 10, 11):
        lines.append("Snow is forecast, likely the first of the year: invent a place for it.")
    if share_titles and ctx.get("titles"):
        evs = ctx.get("events") or []
        if evs:
            lines.append("On the family calendar (one-off events; weekly lessons and clubs are left out):")
            for e in evs:
                when = _day(e["from"]) + (f" to {_day(e['to'])}" if e["to"] != e["from"] else "")
                lines.append(f"  - {when}{' (all day)' if e.get('all_day') else ''}: {e['title']}")
        else:
            lines.append("Nothing out of the ordinary is on the family calendar.")
    elif ctx.get("calendar"):
        counts = ", ".join(f"{n} {k}" for k, n in sorted(ctx["calendar"].items()))
        lines.append(f"The calendar has (by kind, titles not shared): {counts}.")
    for h in ctx.get("hints") or []:
        lines.append(f"The family asked for: {h}")
    if guests:
        if share_titles and cast:
            import scene_guests
            lines.append("Visiting family who will be in the picture with the children:")
            lines += [scene_guests.guest_line(g, cast) for g in guests]
        else:
            adults = sum(g["sex"] in ("man", "woman") for g in guests)
            lines.append(f"Visiting family will be in the picture: {adults} grown-up(s) and "
                         f"{len(guests) - adults} child(ren).")
    return lines


def build_request(*, brief: list[str], settings: list[dict], styles: list[dict],
                  compositions: list[dict], premises: list[dict], places: dict,
                  recent_settings_: list[str], recent_styles: list[str], shortlist: list[str],
                  month: int, reasons: list[str], dog_moods: list[dict] | None = None,
                  pictures: int = 1, offer: list[str] | None = None,
                  used: dict | None = None) -> str:
    """`offer` is the listed ids worth showing (None: all of them); a place whose theme the wall
    already has is not shown, because showing it and then refusing it spends an attempt.
    `used` is `scene_memory.used_themes`."""
    def short(text: str, n: int = 150) -> str:
        text = " ".join(text.split())
        return text if len(text) <= n else text[:n - 1].rsplit(" ", 1)[0] + "…"
    rows = []
    for s in settings:
        if offer is not None and s["id"] not in offer:
            continue
        when = ("in season" if month in s.get("season", []) else
                "for an occasion" if not s.get("season") else "out of season")
        rows.append(f"  {s['id']} ({when}): {short(s['setting'])}")
    if not rows:
        rows = ["  (none this run: every listed place is a theme the wall already has)"]
    themes = []
    if used:
        order = sorted(used, key=lambda k: (used[k]["last"], k), reverse=True)
        themes = [
            "THEMES THE WALL ALREADY HAS (the theme, then the pictures that used it):",
            *[f"  {k}: {', '.join(used[k]['places'])}" for k in order],
            "A new picture is a new THEME: a different KIND of place, not a new flavour of one "
            "of these. A library, a bookshop and a book fair are one theme; so are two markets. "
            "Neither choose nor invent a place that belongs to any theme above.",
            "",
        ]
    one = ('{"setting": "<listed id, or null>", "new_setting": null or {"id": "<short-kebab-id>", '
           '"theme": "<the KIND of place, one or two plain words>", '
           '"setting": "...", "crowd": "...", "tags": ["..."], "wardrobe": "... or omit"}, '
           '"style": "<id>", "camera": "<id>", "premise": "<id>", '
           + ('"dog": "<mood id>", ' if dog_moods else "") + '"why": "<one sentence>"}')
    parts = [
        "Choose this week's picture." if pictures == 1 else
        "Choose this run's TWO pictures. They hang side by side and the family picks one, so they "
        "must be two different ideas: the first answers the week, the second is something else "
        "entirely — a different place and a different style.",
        "",
        "THE WEEK",
        *brief,
        "",
        "SETTINGS YOU MAY CHOOSE (id, then a short description):",
        *rows,
        "",
        f"Recently on the wall, newest first — do not repeat these: {', '.join(recent_settings_) or 'none'}.",
        (f"If nothing in the week calls for a particular place, choose one of these (drawn at "
         f"random): {', '.join(shortlist)}." if shortlist else
         "If nothing in the week calls for a particular place, invent one."),
        "",
        *themes,
        "STYLES: " + "; ".join(f"{s['id']} ({s.get('label', s['id'])})" for s in styles
                                if s["id"] not in recent_styles),
        "CAMERAS: " + "; ".join(f"{c['id']} ({c.get('label', c['id'])})" for c in compositions),
        "PREMISES: " + "; ".join(f"{p['id']} ({p.get('label', p['id'])})" for p in premises),
        "",
        "HOW TO CHOOSE",
        "- A notable event this week (a fair, a trip, a party, a holiday, visiting family) should "
        "shape the picture. Theme it on the event's KIND of place or activity, not on the literal "
        "event: a ski trip can be a ski mountain, a birthday is a party.",
        "- Invent a NEW place (`new_setting`) at least every other picture. Use a listed setting when "
        "one already fits this week's event exactly; otherwise surprise the children with "
        "somewhere they have not been."
        + (" At least one of the two pictures is a new place." if pictures == 2 else ""),
        "- A new setting is anywhere a child would love, real or imagined, in plain words: what is "
        "there, the light, the time of day. Be bold: it does not have to be somewhere they could "
        "really go. No person's name; describe rather than name anything from a film, a book or "
        "a brand. `setting` about 20 to 60 words; `crowd` about 10 to 40 words listing the OTHER "
        "people, animals and objects around; `tags` the 1 to 3 CLOSEST of: " + ", ".join(
            k for k in places if k != "pool") + " (pick the nearest even when none is exact); "
        "`theme` what KIND of place it is in one or two plain words (zoo, bakery, lighthouse); "
        "`wardrobe` optional, clothes only, with every face left visible.",
        "- Pick a style that suits the place and the season, and a camera that suits the style."
        + (" Use premise `plain` for no more than two pictures running; the others are built to "
           "be drawn." if len(premises) > 1 else ""),
        *(["- The family dog is in every picture, on his own and never with the children. Choose "
           "what he is up to (`dog`) from this list, one that fits your setting's places; "
           "`hiding` is a fine choice for a seek-and-find picture, and something funny suits most "
           "weeks: " + "; ".join(f"{m['id']} ({' '.join(m['do'].split())}; places: "
                                 f"{', '.join(m['places'])})" for m in dog_moods)]
           if dog_moods else []),
        "",
        "Answer exactly this JSON:",
        one if pictures == 1 else '{"pictures": [' + one + ", " + one + "]}",
    ]
    if reasons:
        parts += ["", "Your previous answer was refused because:", *[f"- {r}" for r in reasons],
                  "Answer again, fixing exactly those."]
    return "\n".join(parts)


def parse_answer(raw: str):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        got = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def text_problems(label: str, text, *, lo: int, hi: int, names: list[str]) -> list[str]:
    if not isinstance(text, str) or not text.strip():
        return [f"new_setting.{label} is missing"]
    out = []
    words = len(text.split())
    if not lo <= words <= hi:
        out.append(f"new_setting.{label} is {words} words; it must be {lo} to {hi}")
    bad = sorted({m.group(0).lower() for m in PROFANITY.finditer(text)})
    if bad:
        out.append(f"new_setting.{label} has a swear word ({', '.join(repr(b) for b in bad)})")
    for n in names:
        if re.search(rf"\b{re.escape(n)}\b", text, re.IGNORECASE):
            out.append(f"new_setting.{label} contains a person's name ({n!r})")
    guard = prompt_guard.check(text)
    out += [f"new_setting.{label}: {why}" for _, why in list(guard.findings) + list(guard.advisories)]
    return out


def repair(answer, *, compositions: list[dict], places: dict, rng: random.Random,
           names: list[str] = ()) -> list[str]:
    """Mend IN PLACE what is not worth a refusal, and say what was mended (2026-11-12).

    A refusal throws away the whole answer, both pictures, over the one slip; four of the six
    reasons that cost the wall two runs were a place tag outside the list. So an unlisted tag is
    dropped (and, when none is left, read off the place's own words), an unknown camera is
    drawn, and a missing reason is filled in. Nothing here changes what the picture is of."""
    notes: list[str] = []
    if not isinstance(answer, dict):
        return notes
    new = answer.get("new_setting")
    if isinstance(new, dict):
        # The theme is what LATER runs compare against, so a place always leaves with one. A
        # missing or unusable one is read off the id, which is what a place had before themes.
        theme = new.get("theme")
        ok = (isinstance(theme, str) and THEME_RE.match(theme.strip())
              and len(theme.split()) <= 4 and not PROFANITY.search(theme)
              and not any(re.search(rf"\b{re.escape(n)}\b", theme, re.IGNORECASE) for n in names))
        if ok:
            new["theme"] = " ".join(theme.lower().split())
        elif isinstance(new.get("id"), str) and ID_RE.match(new["id"]):
            new["theme"] = new["id"].replace("-", " ")
            if theme is not None:
                notes.append(f"theme {theme!r} is not one to four plain words; read off the id")
        else:
            new.pop("theme", None)
        allowed = [k for k in places if k != "pool"]
        given = new.get("tags")
        given = [given] if isinstance(given, str) else given if isinstance(given, list) else []
        kept: list[str] = []
        for t in given:
            t = t.strip().lower() if isinstance(t, str) else None
            if t in allowed and t not in kept:
                kept.append(t)
        kept = kept[:3]
        if not kept and allowed:
            text = new.get("setting") if isinstance(new.get("setting"), str) else ""
            kept = [t for t in allowed if re.search(rf"\b{t}\b", text, re.IGNORECASE)][:3]
            if not kept:
                # `meadow` is open ground, the least wrong guess for a place like no other; it
                # only matters if the activity writer fails and the table deals instead.
                kept = [next((t for t in (("indoor",) if INSIDE.search(text) else ()) + ("meadow",)
                              if t in allowed), allowed[0])]
        if kept != given:
            notes.append(f"tags {given!r} are not all listed; using {kept!r}")
            new["tags"] = kept
        if isinstance(new.get("wardrobe"), str) and FACE_GEAR.search(new["wardrobe"]):
            # Not mended and not refused: the generator already says every face stays visible.
            notes.append("wardrobe names face gear ("
                         + ", ".join(sorted({m.group(0).lower() for m in FACE_GEAR.finditer(new["wardrobe"])}))
                         + "); kept, the generator's faces-visible rule stands")
    cams = [c["id"] for c in compositions]
    if cams and answer.get("camera") not in cams:
        pick = rng.choice(cams)
        notes.append(f"camera {answer.get('camera')!r} is not listed; drew {pick!r}")
        answer["camera"] = pick
    why = answer.get("why")
    if not isinstance(why, str) or not why.strip():
        notes.append("why was missing")
        answer["why"] = "(no reason given)"
    elif len(why) > 400:
        notes.append("why was cut to 400 characters")
        answer["why"] = why[:399].rsplit(" ", 1)[0] + "…"
    return notes


def problems(answer, *, settings: list[dict], styles: list[dict], compositions: list[dict],
             premises: list[dict], places: dict, recent_styles: list[str],
             names: list[str], recent_settings_: list[str] = (),
             themes: dict | None = None) -> list[str]:
    """`themes` is {"table": scene_memory.load_themes(), "used": scene_memory.used_themes(...)};
    without it nothing is compared by theme."""
    if not isinstance(answer, dict):
        return ["the answer was not a JSON object"]
    out: list[str] = []

    def theme_problems(place: dict) -> list[str]:
        if not themes:
            return []
        used = themes["used"]
        return [f"the theme {k!r} is already on the wall ({', '.join(used[k]['places'])}); "
                "choose a different KIND of place, not another one like it"
                for k in scene_memory.clashes(setting_themes(place, themes["table"]), used)]
    ids = {s["id"] for s in settings}
    sid, new = answer.get("setting"), answer.get("new_setting")
    if bool(sid) == bool(new):
        out.append("give exactly one of `setting` (a listed id) or `new_setting`")
    elif sid:
        if sid not in ids:
            out.append(f"setting {sid!r} is not one of the listed ids")
        elif sid in recent_settings_ and ids - set(recent_settings_):
            out.append(f"setting {sid!r} was on the wall recently; choose another")
        else:
            out += theme_problems({"id": sid})
    else:
        if not isinstance(new, dict):
            return out + ["new_setting must be an object"]
        nid = new.get("id")
        if not isinstance(nid, str) or not ID_RE.match(nid):
            out.append("new_setting.id must be 3 to 33 lowercase letters, digits and dashes")
        elif nid in ids:
            out.append(f"new_setting.id {nid!r} is already a listed setting; use `setting` instead")
        elif nid in recent_settings_:
            out.append(f"new_setting.id {nid!r} was on the wall recently; invent a different place")
        for label in ("setting", "crowd") + (("wardrobe",) if new.get("wardrobe") else ()):
            lo, hi = WORDS[label]
            out += text_problems(label, new.get(label), lo=lo, hi=hi, names=names)
        # Tags are mended by `repair`, never refused; all that is left to check is the shape.
        if not isinstance(new.get("tags"), list):
            out.append("new_setting.tags must be a list")
        if isinstance(nid, str) and ID_RE.match(nid) and nid not in recent_settings_:
            out += theme_problems({**new, "invented": True})
    style_ids = {s["id"]: s for s in styles}
    st = answer.get("style")
    if st not in style_ids:
        out.append(f"style {st!r} is not one of the listed styles")
    elif st in recent_styles and len(recent_styles) < len(style_ids):
        out.append(f"style {st!r} was on the wall recently; choose another")
    if answer.get("camera") not in {c["id"] for c in compositions}:
        out.append(f"camera {answer.get('camera')!r} is not one of the listed cameras")
    prem = next((p for p in premises if p["id"] == answer.get("premise")), None)
    if prem is None:
        out.append(f"premise {answer.get('premise')!r} is not one of the listed premises")
    elif st in style_ids and style_ids[st].get("family", "illustration") not in prem["families"]:
        out.append(f"premise {prem['id']!r} cannot be drawn in style {st!r}")
    why = answer.get("why")
    if not isinstance(why, str) or not why.strip() or len(why) > 400:
        out.append("why must be one sentence")
    return out


def pair_problems(pair: list[dict], settings: list[dict], styles: list[dict],
                  recent_styles: list[str], themes: dict | None = None) -> list[str]:
    """What makes two individually good answers a bad PAIR. The household's report (2026-10-28):
    two pictures a run, and they were the same picture twice."""
    out = []
    a, b = (to_setting(p, settings) for p in pair)
    if a["id"] == b["id"]:
        out.append("the two pictures are the same place; make the second somewhere else")
    elif themes:
        both = sorted(setting_themes(a, themes["table"]) & setting_themes(b, themes["table"]))
        if both:
            out.append(f"the two pictures are one theme ({', '.join(both)}); make the second a "
                       "different KIND of place")
    fresh = [s["id"] for s in styles if s["id"] not in recent_styles]
    if pair[0]["style"] == pair[1]["style"] and len(fresh) >= 2:
        out.append("the two pictures use the same style; give the second a different one")
    if not (a.get("invented") or b.get("invented")):
        out.append("neither picture is a new place; invent one of them (`new_setting`)")
    return out


def decisions(frozen: dict) -> list[dict]:
    """The decision(s) a frozen file holds: two since 2026-10-28, one before."""
    return list(frozen.get("decisions") or [frozen])


def to_setting(answer: dict, settings: list[dict]) -> dict:
    """The setting entry the rest of the pipeline draws: a catalog row, or the invented one in
    the same shape (no season — it was chosen for this run — and marked as the director's)."""
    if answer.get("setting"):
        return next(s for s in settings if s["id"] == answer["setting"])
    new = answer["new_setting"]
    out = {"id": new["id"], "season": [], "setting": " ".join(new["setting"].split()),
           "crowd": " ".join(new["crowd"].split()), "tags": list(new["tags"]), "invented": True}
    if new.get("wardrobe"):
        out["wardrobe"] = " ".join(new["wardrobe"].split())
    if isinstance(new.get("theme"), str) and new["theme"].strip():
        out["theme"] = " ".join(new["theme"].split())
    return out


def dog_choice(answer: dict, setting: dict, dog_moods: list[dict], month: int,
               log=sys.stderr) -> str | None:
    """The dog mood the director chose, if it fits the chosen setting and the season; else None,
    which scene-week reads as "draw one". A misfit dog is not worth refusing a whole decision
    over — the picture is still the director's, only his pastime is drawn."""
    import scene_activities  # noqa: E402
    import scene_dog  # noqa: E402
    mid = answer.get("dog")
    season = scene_activities.SEASON_OF_MONTH[month]
    fits = {m["id"] for m in scene_dog.fitting(dog_moods, setting.get("tags", []), season)}
    if mid in fits:
        return mid
    print(f"director: dog {mid!r} does not fit {setting['id']} this season; it will be drawn",
          file=log)
    return None


def fal_director(prompt: str, purpose: str) -> str:
    import fal_api  # noqa: E402  (imported here so the selftest and dry runs need no key)
    return fal_api.text(prompt, purpose, model=MODEL, system_prompt=SYSTEM)


def decide(run: str, *, ctx: dict | None, settings: list[dict], styles: list[dict],
           compositions: list[dict], premises: list[dict], places: dict, wall_rows: list[dict],
           recent_styles: list[str], guests: list[dict], cast: dict | None, share_titles: bool,
           month: int, names: list[str], ask: Callable[[str, str], str] | None = None,
           where: pathlib.Path | None = None, rng: random.Random | None = None,
           freeze: bool = True, extra_check: Callable[[dict], list[str]] | None = None,
           dog_moods: list[dict] | None = None, pictures: int = 1,
           themes: dict | None = None, log=sys.stderr) -> dict | None:
    """The run's decision: {setting (a full entry), style, camera, premise, why, ...}, frozen on
    first success. None means "use the rotation" — the reason has been printed to `log`.

    With `pictures=2` (2026-10-28) it is two decisions, `{"decisions": [first, second], ...}`,
    for the two candidates hung side by side: different places, different styles where the wall
    leaves two to choose from, and at least one place invented. `decisions()` reads either shape.

    `extra_check(setting)` is the caller's own refusal of a chosen setting (scene-week: an
    invented place the activity table cannot fill, when the table is what deals activities).

    With `dog_moods` the director also chooses the dog's mood. The frozen decision then carries
    a `dog` key: a mood id, or null for "draw one". A decision with NO `dog` key predates the
    choice and means hiding, which is what its pictures were drawn with.

    `themes` ({"table", "used"}, from `scene_memory`) is the wall's theme memory: a listed place
    whose theme is taken is not offered, and any answer with a taken theme is refused."""
    path = path_for(run, where)
    frozen = load_frozen(path)
    if frozen is not None:
        return frozen
    # Swimwear stays an adult's `--setting`; nothing the director reads can choose it. Nor can it
    # choose a `manual` setting (this year's costumes, a one-off): until 2026-10-28 those shared
    # `season: []` with the true occasions and were offered as "for an occasion", so anything
    # festive on the calendar drew the same hand-authored Halloween picture again.
    pool = [s for s in settings if not s.get("swimwear") and not s.get("manual")]
    if not pool:
        print("director: no setting it may choose; using the rotation", file=log)
        return None
    rng = rng or random.SystemRandom()
    recent = recent_settings(wall_rows, [s["id"] for s in settings] + list(invented_places(where)))
    used = (themes or {}).get("used") or {}
    free = [s for s in pool if not (themes and scene_memory.clashes(
        setting_themes(s, themes["table"]), used))]
    offer = [s["id"] for s in free]
    fresh_in_season = [s["id"] for s in free if month in s.get("season", []) and s["id"] not in recent]
    # With a theme memory the nudge is only ever a fresh place IN SEASON; when there is none
    # the request says "invent one" rather than suggesting a summer fair in November.
    candidates_ = fresh_in_season or ([] if themes else
                                      [i for i in offer if i not in recent] or offer)
    shortlist = rng.sample(candidates_, min(SHORTLIST, len(candidates_)))
    brief = brief_lines(ctx, guests, cast, share_titles)
    ask = ask or fal_director
    reasons: list[str] = []
    attempts = 0

    def note(outcome: str, **more) -> None:
        record(run, {"attempt": attempts, "outcome": outcome, "dry": not freeze, "model": MODEL,
                     "prompt_version": PROMPT_VERSION, **more}, where, log)

    for attempt in range(ATTEMPTS):
        request = build_request(brief=brief, settings=pool, styles=styles, compositions=compositions,
                                premises=premises, places=places, recent_settings_=recent,
                                recent_styles=recent_styles, shortlist=shortlist, month=month,
                                reasons=reasons, dog_moods=dog_moods, pictures=pictures,
                                offer=offer, used=used)
        guard = prompt_guard.check(request)
        if guard.findings or (guard.advisories and not share_titles):
            why = "; ".join(w for _, w in list(guard.findings) + list(guard.advisories))
            print(f"director: the request failed prompt_guard ({why}); not sent — using the "
                  "rotation", file=log)
            note("not sent", reasons=[why])
            return None
        attempts += 1
        try:
            raw = ask(request, f"scene director {run} (try {attempt + 1})")
        except (SystemExit, OSError, ValueError, KeyError) as err:
            print(f"director: could not be reached ({err}); using the rotation this run, and "
                  "asking again next run", file=log)
            note("unreachable", request=request, reasons=[str(err)])
            return None
        def check(one, prefix: str = "") -> list[str]:
            got = problems(one, settings=pool, styles=styles, compositions=compositions,
                           premises=premises, places=places, recent_styles=recent_styles,
                           names=names, recent_settings_=recent, themes=themes)
            if not got and extra_check is not None:
                got = extra_check(to_setting(one, pool))
            return [prefix + r for r in got]

        answer = parse_answer(raw)
        repairs: list[str] = []

        def mend(one, prefix: str = "") -> None:
            repairs.extend(prefix + n for n in repair(one, compositions=compositions,
                                                      places=places, rng=rng, names=names))

        if answer is None:
            reasons = ["the answer was not JSON"]
        elif pictures == 1:
            picked = [answer]
            mend(answer)
            reasons = check(answer)
        else:
            picked = answer.get("pictures")
            if not (isinstance(picked, list) and len(picked) == 2):
                reasons = ["give `pictures` as a list of exactly two objects"]
            else:
                mend(picked[0], "picture 1: ")
                mend(picked[1], "picture 2: ")
                reasons = check(picked[0], "picture 1: ") + check(picked[1], "picture 2: ")
                if not reasons:
                    reasons = pair_problems(picked, pool, styles, recent_styles, themes)
        for n in repairs:
            print(f"director: mended — {n}", file=log)
        note("refused" if reasons else "taken", request=request, raw=raw, answer=answer,
             repairs=repairs, reasons=reasons)
        if not reasons:
            chosen = []
            for one in picked:
                d = {"setting": to_setting(one, pool), "style": one["style"],
                     "camera": one["camera"], "premise": one["premise"],
                     "why": " ".join(one["why"].split())}
                if dog_moods:
                    d["dog"] = dog_choice(one, d["setting"], dog_moods, month, log=log)
                chosen.append(d)
            meta = {"shortlist": shortlist, "recent": recent, "themes": sorted(used),
                    "shared_titles": share_titles,
                    "guests": [g["id"] for g in guests], "model": MODEL,
                    "prompt_version": PROMPT_VERSION, "attempts": attempts,
                    "decided_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
            out = ({"run": run, "source": "director", **chosen[0], **meta} if pictures == 1 else
                   {"run": run, "source": "director", "decisions": chosen,
                    "why": chosen[0]["why"], **meta})
            if freeze:
                _freeze(path, out)
            return out
        print(f"director: answer {attempt + 1} refused:\n  - " + "\n  - ".join(reasons), file=log)
    print(f"director: refused {ATTEMPTS} times; using the rotation", file=log)
    return None


# ---------------------------------------------------------------------------------------------

CHECKS = 0


def selftest() -> None:
    import io
    import tempfile
    settings = [
        {"id": "autumn-forest", "season": [9, 10, 11], "setting": "a forest in autumn", "crowd": "a fox", "tags": ["forest"]},
        {"id": "book-fair", "season": [10, 3], "setting": "a school hall full of book stalls", "crowd": "parents", "tags": ["indoor"]},
        {"id": "birthday-party", "season": [], "setting": "a garden party", "crowd": "balloons", "tags": ["party"]},
        {"id": "swim-pool", "season": [], "swimwear": True, "setting": "a pool", "crowd": "lifeguard", "tags": ["pool"]},
        {"id": "costume-fair", "season": [], "manual": True, "setting": "this year's costume fair", "crowd": "costumes", "tags": ["indoor"]},
        {"id": "snowy-hill", "season": [12, 1, 2], "setting": "a snowy hill", "crowd": "sledges", "tags": ["snow"]},
    ]
    styles = [{"id": s, "label": s, "family": "render" if s == "claymation" else "illustration"}
              for s in ("house", "anime", "claymation", "cozy-painted")]
    cams = [{"id": "eye-level", "label": "eye level"}, {"id": "high-angle", "label": "from above"}]
    prems = [{"id": "plain", "label": "plain", "families": ["illustration", "render", "anime"]},
             {"id": "cutaway", "label": "cutaway", "families": ["illustration"]}]
    places = {"forest": "", "indoor": "", "party": "", "pool": "", "snow": "", "mountain": "", "town": ""}
    ctx = {"from": "2026-10-21", "to": "2026-10-27", "weather_line": "a crisp, sunny autumn week",
           "holidays": [], "calendar": {"celebration": 1}, "titles": True,
           "events": [{"title": "Ski trip", "from": "2026-10-24", "to": "2026-10-25", "all_day": True}],
           "hints": []}
    good = {"setting": "book-fair", "new_setting": None, "style": "anime", "camera": "eye-level",
            "premise": "plain", "why": "There is a book fair at school this week."}
    invented = {"setting": None, "new_setting": {
        "id": "ski-mountain", "setting": "a sunny ski mountain with groomed runs between tall dark "
        "pines, a chairlift climbing behind, a wooden lodge with a smoking chimney at the bottom",
        "crowd": "skiers and snowboarders, a ski instructor leading small children in a line, a "
        "dog in the snow", "tags": ["mountain", "snow"], "wardrobe": "bright puffy ski jackets "
        "and snow trousers, a different colour each"},
        "style": "cozy-painted", "camera": "high-angle", "premise": "plain", "why": "A ski trip."}
    failures: list[str] = []

    def common(**kw):
        base = dict(ctx=ctx, settings=settings, styles=styles, compositions=cams, premises=prems,
                    places=places, wall_rows=[{"id": "2026w42-autumn-forest-gpt"}],
                    recent_styles=["house"], guests=[], cast=None, share_titles=True, month=10,
                    names=["Robin", "Sam"], rng=random.Random(1), log=io.StringIO())
        base.update(kw)
        return base

    def answers(*seq):
        calls: list[str] = []
        it = iter(seq)

        def ask(prompt, purpose):
            calls.append(prompt)
            got = next(it)
            if isinstance(got, BaseException):
                raise got
            return got if isinstance(got, str) else json.dumps(got)
        return ask, calls

    def check(label, cond):
        global CHECKS
        CHECKS += 1
        if not cond:
            failures.append(label)

    with tempfile.TemporaryDirectory() as tmp:
        where = pathlib.Path(tmp)
        ask, calls = answers(good)
        got = decide("2026-W43b", ask=ask, where=where, **common())
        check("a listed setting is taken", got and got["setting"]["id"] == "book-fair" and len(calls) == 1)
        check("and frozen", path_for("2026-W43b", where).exists())
        check("the brief reached the model", "Ski trip" in calls[0])
        check("no holiday, no invent-for-it line", "Invent a place for the holiday" not in calls[0])
        check("a holiday asks for an invented place", "Invent a place for the holiday" in "\n".join(
            brief_lines({**ctx, "holidays": ["Halloween week: pumpkins"]}, [], None, True)))
        check("an autumn first snow asks for one too", "first of the year" in "\n".join(
            brief_lines({**ctx, "weather": {"precip": "snow"}}, [], None, True)))
        check("swimwear is never offered", "swim-pool" not in calls[0])
        check("a manual setting is never offered", "costume-fair" not in calls[0])
        check("a recent style is not offered", "house (" not in calls[0].split("STYLES:")[1].split("\n")[0])
        check("a recent setting is named", "do not repeat these: autumn-forest" in calls[0])
        ask, calls = answers(Exception("must not be called"))
        again = decide("2026-W43b", ask=ask, where=where, **common())
        check("a frozen decision is reused without a call", again == got and not calls)

        ask, calls = answers(invented)
        got = decide("2026-W44", ask=ask, where=where, **common())
        check("an invented setting is drawn in the catalog's shape",
              got and got["setting"].get("invented") and got["setting"]["tags"] == ["mountain", "snow"])

        bad = json.loads(json.dumps(invented))
        bad["new_setting"]["setting"] = ("a ski mountain where Robin waves under a big banner "
                                         "that says \"welcome\", pines and a lodge and a chairlift "
                                         "behind them in the sun")
        bad["new_setting"]["tags"] = ["pool"]
        bad["style"] = "house"
        ask, calls = answers(bad, invented)
        log = io.StringIO()
        got = decide("2026-W45", ask=ask, where=where, **common(log=log))
        text = log.getvalue()
        for needle in ("'Robin'", "'house' was on the wall"):
            check(f"refusal names {needle}", needle in text)
        # LOOSENED 2026-11-12. Each of these was a refusal, and between them they cost two runs.
        for needle in ("'banner'", "quotation", "tags must", "written words"):
            check(f"no longer a refusal: {needle}", needle not in text)
        check("an unlisted tag is mended and said so", "mended" in text and "['pool']" in text)
        real_world = ("a harbour fish market with hand-painted signs and banners over the stalls, "
                      "a 'ring-the-bell' game, old photos pinned up, and children swimming off "
                      "the quay with the word OPEN chalked on a board")
        check("signs, banners, quotes, photos and swimming are all fine now",
              not text_problems("setting", real_world, lo=1, hi=60, names=[]))
        check("a swear word is still refused, and named",
              "'shitty'" in " ".join(text_problems("setting", "a shitty little fairground at dusk",
                                                   lo=1, hi=60, names=[])))
        check("a name is still refused", text_problems("crowd", "Sam and a juggler", lo=1, hi=60,
                                                       names=["Sam"]))
        check("a long, rich description is allowed", not text_problems(
            "setting", " ".join(["lanterns"] * 110), lo=WORDS["setting"][0], hi=WORDS["setting"][1],
            names=[]))

        def mended(new_setting, **top):
            one = {"new_setting": new_setting, "camera": "eye-level", "why": "x", **top}
            return one, repair(one, compositions=cams, places=places, rng=random.Random(2))
        one, notes = mended({"setting": "a moon base", "tags": ["space", "Snow ", "snow"]})
        check("a listed tag survives its unlisted neighbours", one["new_setting"]["tags"] == ["snow"] and notes)
        one, notes = mended({"setting": "a rope bridge through a misty forest canopy", "tags": ["jungle"]})
        check("no listed tag: read off the place's own words", one["new_setting"]["tags"] == ["forest"])
        one, notes = mended({"setting": "the control room of a submarine", "tags": ["underwater"]})
        check("no tag and no word: a room is indoor", one["new_setting"]["tags"] == ["indoor"])
        one, notes = mended({"setting": "the rings of a far planet", "tags": None})
        check("nothing to go on: a tag is still given", len(one["new_setting"]["tags"]) == 1)
        one, notes = mended({"setting": "a snowy hill", "tags": ["snow"]})
        check("good tags are left alone and nothing is reported", not notes)
        one, notes = mended({"setting": "a moon base", "tags": ["snow"], "wardrobe": "space helmets"})
        check("face gear is noted, kept and not refused",
              one["new_setting"]["wardrobe"] == "space helmets" and "helmets" in " ".join(notes))
        one, notes = mended({"setting": "a snowy hill", "tags": ["snow"]}, camera="drone", why="")
        check("an unknown camera is drawn and a missing reason filled in",
              one["camera"] in ("eye-level", "high-angle") and one["why"] and len(notes) == 2)
        check("the retry quotes the reasons", len(calls) == 2 and "previous answer was refused" in calls[1])
        check("and the retry is taken", got and got["setting"]["id"] == "ski-mountain")

        ask, calls = answers(*["not json", {**good, "setting": "swim-pool"}] * (ATTEMPTS // 2))
        got = decide("2026-W46", ask=ask, where=where, **common())
        check("refused every time falls back and freezes nothing",
              got is None and not path_for("2026-W46", where).exists() and len(calls) == ATTEMPTS)
        kept = [json.loads(ln) for ln in
                (where / "log" / "2026-W46.jsonl").read_text(encoding="utf-8").splitlines()]
        check("every attempt is logged with its request, raw answer and reasons",
              len(kept) == ATTEMPTS and kept[0]["raw"] == "not json" and kept[0]["request"]
              and kept[1]["answer"]["setting"] == "swim-pool" and kept[1]["reasons"]
              and all(k["outcome"] == "refused" for k in kept))
        taken = [json.loads(ln) for ln in
                 (where / "log" / "2026-W45.jsonl").read_text(encoding="utf-8").splitlines()]
        check("a taken answer is logged too, after the refused one",
              [k["outcome"] for k in taken] == ["refused", "taken"] and taken[0]["repairs"])
        record("2026-W46", {"outcome": "rotation", "settings": ["book-fair"]}, where)
        import contextlib
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            show_log("2026-W46", where)
        check("the log reads back", "REFUSED" in shown.getvalue() and "=> rotation: book-fair" in shown.getvalue())

        ask, calls = answers(SystemExit("FAL_KEY is not set"))
        check("unreachable falls back", decide("2026-W47", ask=ask, where=where, **common()) is None)

        ask, calls = answers({**good, "setting": "autumn-forest"}, good)
        log = io.StringIO()
        got = decide("2026-W40", ask=ask, where=where, **common(log=log))
        check("a recent setting is refused, not just named",
              "'autumn-forest' was on the wall recently" in log.getvalue()
              and got and got["setting"]["id"] == "book-fair")
        recent_new = {**invented, "new_setting": {**invented["new_setting"], "id": "ski-mountain"}}
        ask, calls = answers(recent_new, good)
        log = io.StringIO()
        decide("2026-W41", ask=ask, where=where,
               **common(log=log, wall_rows=[{"id": "2026w44-ski-mountain-gpt"}]))
        check("a recent invented place is refused", "'ski-mountain' was on the wall recently"
              in log.getvalue())
        ask, calls = answers({**good, "setting": "autumn-forest"})
        got = decide("2026-W39", ask=ask, where=where, **common(wall_rows=[
            {"id": f"2026w3{i}-{s}-gpt"} for i, s in enumerate(
                ("autumn-forest", "book-fair", "birthday-party", "snowy-hill"))]))
        check("when every setting is recent, recency gives way",
              got and got["setting"]["id"] == "autumn-forest")

        wrong_family = {**good, "style": "claymation", "premise": "cutaway"}
        ask, calls = answers(*[wrong_family] * ATTEMPTS)
        check("a premise outside the style's family is refused",
              decide("2026-W48", ask=ask, where=where, **common()) is None)

        ask, calls = answers(good)
        got = decide("2026-W49", ask=ask, where=where, freeze=False, **common())
        check("freeze=False (a dry run) writes nothing", got and not path_for("2026-W49", where).exists())

        moods = [{"id": "hiding", "weight": 3, "do": "hiding", "places": ["forest", "indoor"]},
                 {"id": "leaf-pile", "weight": 1, "do": "in a pile of leaves", "places": ["forest"],
                  "seasons": ["autumn"]},
                 {"id": "snow-nose", "weight": 1, "do": "nose in the snow", "places": ["snow"]}]
        ask, calls = answers({**good, "setting": "autumn-forest", "dog": "leaf-pile"})
        got = decide("2026-W51", ask=ask, where=where, dog_moods=moods,
                     **common(wall_rows=[]))
        check("the dog's moods are offered", "leaf-pile (in a pile of leaves" in calls[0]
              and '"dog": "<mood id>"' in calls[0])
        check("a fitting dog mood is kept", got and got.get("dog") == "leaf-pile")
        ask, calls = answers({**good, "dog": "snow-nose"})
        got = decide("2026-W52", ask=ask, where=where, dog_moods=moods, **common())
        check("a dog mood that does not fit the place is drawn, not refused",
              got and "dog" in got and got["dog"] is None and len(calls) == 1)
        ask, calls = answers(good)
        got = decide("2026-W53", ask=ask, where=where, **common())
        check("without moods there is no dog key and no dog line", got and "dog" not in got
              and '"dog"' not in calls[0])

        ask, calls = answers({"pictures": [good, invented]})
        got = decide("2026-W44b", ask=ask, where=where, pictures=2, **common())
        check("two pictures are asked for", calls and '"pictures": [' in calls[0]
              and "TWO pictures" in calls[0])
        check("two different pictures are taken and frozen",
              got and [d["setting"]["id"] for d in decisions(got)] == ["book-fair", "ski-mountain"]
              and decisions(load_frozen(path_for("2026-W44b", where)))[1]["style"] == "cozy-painted")
        check("a single decision reads as one", decisions({"setting": {"id": "x"}}) == [{"setting": {"id": "x"}}])
        same = {**good, "style": "cozy-painted"}
        ask, calls = answers({"pictures": [good, same]}, {"pictures": [good, invented]})
        log = io.StringIO()
        got = decide("2026-W45b", ask=ask, where=where, pictures=2, **common(log=log))
        for needle in ("same place", "neither picture is a new place"):
            check(f"a pair refusal names {needle!r}", needle in log.getvalue())
        check("and the retry is taken", got and len(decisions(got)) == 2)
        twin = {**invented, "style": "anime", "new_setting": {**invented["new_setting"], "id": "ski-hill"}}
        ask, calls = answers(*[{"pictures": [good, twin]}] * ATTEMPTS)
        log = io.StringIO()
        got = decide("2026-W46b", ask=ask, where=where, pictures=2, **common(log=log))
        check("a pair in one style is refused", got is None and "same style" in log.getvalue())
        ask, calls = answers({"pictures": [{**good, "setting": "nowhere"}, invented]},
                             *["nope"] * (ATTEMPTS - 1))
        log = io.StringIO()
        decide("2026-W47b", ask=ask, where=where, pictures=2, **common(log=log))
        check("a bad picture is named by its place in the pair",
              "picture 1: setting 'nowhere'" in log.getvalue())

        # THEMES (2026-11-12): a library, then a book fair, then a bookshop was one picture
        # bought three times, and every one of them was a "different place".
        table = scene_memory.load_themes()
        used = scene_memory.used_themes([{"id": "2026w45-big-library-anime-gpt", "at": "2026-11-05"}],
                                        ["big-library"], table, dt.date(2026, 11, 12))
        themes = {"table": table, "used": used}
        check("the wall's library is the books theme", list(used) == ["books"])

        def shop(**new_setting):
            base = {"id": "paper-nook", "theme": "shop", "tags": ["indoor"],
                    "setting": "a crooked little shop with a bay window, a ladder on rails, deep "
                               "armchairs under glowing lamps and a cat asleep on the counter",
                    "crowd": "a shopkeeper in a cardigan, a toddler on a stool, a dog under a table"}
            return {**invented, "new_setting": {**base, **new_setting}}
        lighthouse = shop(id="lighthouse-rock", theme="Lighthouse", tags=["town"],
                          setting="a striped lighthouse on a rock with a spiral stair, gulls "
                                  "wheeling, a rowing boat tied up and a keeper's cottage beside it")
        ask, calls = answers(
            good,                                   # a listed place, theme taken
            shop(theme="bookshop"),                 # says so itself
            shop(id="corner-bookshop"),             # the id says so
            shop(setting="a crooked little shop with shelves of books to the ceiling, a reading "
                         "corner with deep armchairs and a story being told by the window"),
        )
        log = io.StringIO()
        got = decide("2026-T1", ask=ask, where=where, themes=themes, **common(log=log, wall_rows=[]))
        text = log.getvalue()
        check("a listed place whose theme is taken is not offered",
              "book-fair" not in calls[0] and "autumn-forest" in calls[0])
        check("the request lists the wall's themes", "THEMES THE WALL ALREADY HAS" in calls[0]
              and "books: big-library" in calls[0] and '"theme"' in calls[0])
        check("a taken theme is refused four ways: listed, declared, by id, by description",
              got is None and text.count("the theme 'books' is already on the wall (big-library)") == 4)
        ask, calls = answers(lighthouse)
        got = decide("2026-T2", ask=ask, where=where, themes=themes, **common(wall_rows=[]))
        check("a new theme is taken, and frozen on the place in lower case",
              got and got["setting"]["theme"] == "lighthouse" and got["themes"] == ["books"]
              and invented_places(where).get("lighthouse-rock") == "lighthouse")
        ask, calls = answers(invented)
        got = decide("2026-T3", ask=ask, where=where, themes=themes, **common(wall_rows=[]))
        check("a place that names no theme gets its id's", got and got["setting"]["theme"] == "ski mountain")
        one = shop(theme="the best f***ing 12 shops!!")
        notes = repair(one, compositions=cams, places=places, rng=random.Random(3))
        check("an unusable theme is read off the id and said so",
              one["new_setting"]["theme"] == "paper nook" and any("theme" in n for n in notes))
        grove = shop(id="pine-hollow", theme="woodland", tags=["forest"],
                     setting="a hollow of tall pines with a rope swing, a stream over stones, "
                             "mushrooms in the moss and shafts of low sun between the trunks")
        forest = {**good, "setting": "autumn-forest"}
        ask, calls = answers({"pictures": [forest, grove]}, {"pictures": [forest, lighthouse]})
        log = io.StringIO()
        got = decide("2026-T4", ask=ask, where=where, pictures=2, themes=themes,
                     **common(log=log, wall_rows=[]))
        check("a pair in one theme is refused, and a pair in two is taken",
              "the two pictures are one theme (forest)" in log.getvalue()
              and got and [d["setting"]["id"] for d in decisions(got)] == ["autumn-forest", "lighthouse-rock"])
        ask, calls = answers(good)
        got = decide("2026-T5", ask=ask, where=where, **common())
        check("without themes nothing is compared and nothing is listed",
              got and got["setting"]["id"] == "book-fair" and "THEMES THE WALL" not in calls[0])
        everything = {"table": table, "used": {k: {"places": ["x"], "last": "2026-11-01"}
                                               for k in ("books", "forest", "snowy-hill")}}
        ask, calls = answers(lighthouse)
        got = decide("2026-T6", ask=ask, where=where, themes=everything, **common(wall_rows=[]))
        listed = calls[0].split("SETTINGS YOU MAY CHOOSE")[1].split("THEMES THE WALL")[0]
        check("every listed theme taken: an occasion is still listed, and invention asked for",
              got and "birthday-party (" in listed and "snowy-hill" not in listed
              and "particular place, invent one." in listed)

        quiet = {**ctx, "titles": False, "events": []}
        ask, calls = answers(good)
        decide("2026-W50", ask=ask, where=where, **common(ctx=quiet, share_titles=False))
        check("titles off: no title is sent", "Ski trip" not in calls[0] and "by kind" in calls[0])

    picks = {tuple(random.Random(i).sample(["a", "b", "c", "d", "e", "f"], 3)) for i in range(20)}
    check("the shortlist varies", len(picks) > 5)
    check("recent settings parse ids", recent_settings(
        [{"id": "2026w43b-book-fair-cozy-painted-gpt"}, {"id": "2026w43-ski-mountain-nb2"},
         {"id": "2026w42-book-fair-gpt"}], ["book-fair", "big-library"]) == ["book-fair", "ski-mountain"])
    if failures:
        for f in failures:
            print("  FAIL " + f)
        raise SystemExit(1)
    print(f"scene director OK ({CHECKS} checks)")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--log" in sys.argv:
        rest = sys.argv[sys.argv.index("--log") + 1:]
        raise SystemExit(show_log(rest[0] if rest else None))
    else:
        print(__doc__)
