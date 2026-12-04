#!/usr/bin/env python3
"""Find the children in a generated scene and write its tap-region manifest.

    OP_SERVICE_ACCOUNT_TOKEN="$(cat ~/.config/op-service-token)" \
    op run --env-file=tools/op.env -- \
    python3 tools/scene-regions.py [--provider fal|nous|claude] <id> assets/scenes/<id>.jpg assets/scenes/<id>.json
    python3 tools/scene-regions.py --dog-only   <id> <id>.jpg <id>.json  # patch an existing manifest
    python3 tools/scene-regions.py --heads-only <id> <id>.jpg <id>.json  # ditto, the rail's faces
    --dog-doing "<text>"        what the dog was drawn doing instead of hiding (scene-week passes
                                the same words it gave gen-scene; tools/scene-dog.json)
    --guests-file <list.json>   visiting family drawn in on purpose (scene-week writes it): named
                                to the locator as people who are NOT the portraits

THIS IS THE TAP-REGION LOCATOR, NOT A QUALITY GATE BOLTED ON. The household asked on
2026-09-12 whether the verification step was "the wrong path" — it had been introduced by one
picture with a child facing backwards. The answer is that the wall cannot draw a tap target
without this script whatever the generator does: the regions are what `SceneView.tsx` renders,
and a child who cannot be boxed cannot be tapped. The identity RUBRIC was the thing that had
drifted (it scored eye colour and matched clothes), and it was cut back the same day to what
the household actually means by "that's me": the count, the height order and the hair.

MOVED TO fal.ai the same day. Nous — the previous vision endpoint — is dry, and fal's
`any-llm/vision` serves Gemini 2.5 Flash, which located all three children in the campsite
scene from the WRITTEN description alone in three seconds. The description comes from
`scene_cast.py`, the same module the generator reads, so the finder looks for exactly the
children the prompt asked for.

WP-C of docs/scene-pipeline.md, and it is the BLOCKER rather than a convenience. While each
child was welded to a fixed activity in a fixed third of the frame, regions could be measured
by hand once and reused. From 2026-09-02 they are not: activities are drawn from
scene-activities.json and placement is free from the foreground to the middle distance, which
is what the household asked for. Nothing dynamic can reach the wall until this works.

WHY IT MATTERS MORE THAN IT SOUNDS. `web/src/views/logic/scenes.ts` states the stakes: the
navigation rail is HIDDEN on the scene screen, because on that screen the picture IS the
navigation — you find yourself in it and tap yourself. So a region that misses, or boxes the
wrong child, is not a slightly degraded screen. It is a dead end that looks exactly like a
working one: a child taps herself, nothing happens, and there is no visible way onward.

THEREFORE THIS REFUSES RATHER THAN GUESSES. Five checks, all of which must pass, and a scene
that fails any of them is not written. A failed run costs one week's novelty; the committed
scenes in SCENE_IDS are the floor and the wall keeps showing one of those.

THE DOG IS THE EASTER EGG, AND HE IS NEVER A REASON TO REFUSE. Since 2026-09-15 a second,
cheap call asks where the dog is hiding, and his box goes into the manifest as a top-level
`dog` beside `regions`. A tap there opens his week (`JaxSheet`) rather than a child's screen.
He is optional at every step: not found means no `dog` key, a box that lands on a child's
target is dropped with a note, and `check` never sees him — the children are the navigation
and the dog is a joke, and a joke may not cost the household a picture. `--dog-only` runs
just that pass and patches a manifest the finder already wrote, which is how every scene
approved before the egg existed got one without being re-verified.

A THIRD DOOR, 2026-11-13: `--provider claude` asks the same questions through the `claude`
CLI and the plan login on this machine (tools/claude_vision.py), because fal's vision endpoint
is deprecated, bills $0.01 a request and was the largest line on the bill. Claude answers in
pixels, not in Gemini's 0-1000 order, so that door rewrites the three questions that ask for a
box and converts the answers back (`claude_prompt`, `claude_answer`); the prompt builders are
untouched and the fal request stays byte-identical. A failure of the CLI is an ERROR (exit 1),
never the refusal (exit 3): a picture nobody looked at has not been judged.

DISCLOSURE: the image sent is a generated house asset and the prompt names no one — the
children are addressed as "portrait 1/2/3" and by age, hair and relative size, exactly as the
generator addresses them. `enforce` and `enforce_references` run here as they do everywhere.
"""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request

from PIL import Image, ImageDraw

import claude_vision
import fal_api
import scene_guests  # noqa: E402  (visiting family: the locator's decoys)
from gen_icon_shim import ENDPOINT, data_uri
from prompt_guard import enforce, enforce_references
from scene_cast import avatars, count_words, dog_lines, finder_lines, load_cast, slots

# A vision model that returns TEXT, not an image model.
#
# Overridable, because the right answer depends on what the account can afford. Nous has
# exactly ONE image-generating model and it is paid — but seven free text models, and one of
# them (`stepfun/step-3.7-flash:free`) accepts image input, which would make this whole step
# cost nothing:
#
#     SCENE_VISION_MODEL="stepfun/step-3.7-flash:free" python3 tools/scene-regions.py ...
#
# The default stays the accurate one ON PURPOSE. A wrong box is a dead end that looks like a
# working screen, so this is the last place in the pipeline to economise: a pass costs ~$0.007,
# about 5% of the $0.14 generation it is checking, and a free model that mislocates one child
# in twenty costs far more than it saves. Switch the default only after running both over the
# same scenes and comparing the boxes.
VISION_MODEL = os.environ.get("SCENE_VISION_MODEL", "google/gemini-3.8-flash")

# Which door the vision calls go through. Set once from the CLI; `ask_images` reads it.
PROVIDER = "fal"

# IDENTITY IS HAIR AND RELATIVE SIZE, NOT CLOTHING AND NOT EYES.
#
# 2026-09-05: clothing dropped. Until then each child wore their own accent colour in every
# scene and the match was made on hair plus garment. The household dropped that: real children
# do not wear one colour, and clothes should follow the weather.
#
# 2026-09-12: eye colour dropped too, and the rubric written down as the household means it —
# "maybe what it is is I want the relative size". At scene scale an eye is two pixels on the
# glass; it cannot help a child find herself and it gave the verifier something irrelevant to
# fail a good picture on. The description the matcher works from now comes from scene_cast.py,
# the same words the generator was given, so what is asked for and what is looked for cannot
# drift apart again.
#
# Portraits 2 and 3 are BOTH blonde, so they are separated by hair LENGTH (long vs short) and
# by SIZE. Relative height is the sturdiest signal there is: it survives a hat, a coat and a
# change of season, none of which hair reliably does. Oldest and tallest is portrait 1, then
# 2, then 3.
#
# The portraits and the slots come from the cast sheet (`scene_cast.avatars` / `slots`), so a
# household of one, two, four or five is found the same way. For three they are a.jpg, b.jpg,
# c.jpg and slots (1, 2, 0): portrait p is slot `p % n`, matching `slotForChild` on the wall
# (Child.sortOrder % n) and the generator's attachment order.


def portrait_list(n: int) -> str:
    """`portrait 1, portrait 2, portrait 3` — the order the reference portraits are attached."""
    return ", ".join(f"portrait {i}" for i in range(1, n + 1))


def locate_prompt(cast: dict) -> str:
    """The question `locate` asks. For three children this is, byte for byte, the text it asked
    before the cast could be any size (2026-10-12) — the finder's answers on the existing
    pictures were measured against exactly these words."""
    n = len(cast["children"])
    count = count_words(n)
    if n == 1:
        opening = ("The first image is a picture containing one particular child. The image "
                   "after it is a reference portrait of that child: portrait 1. The child is:\n")
        others, include = "this child", "Include the child."
    else:
        opening = (f"The first image is a picture containing {count} particular children. The "
                   f"{count} images after it are reference portraits of those children, in "
                   f"order: {portrait_list(n)}. The children are:\n")
        others = f"these {count}"
        include = "Include both." if n == 2 else f"Include all {count}."
    return (
        opening
        + finder_lines(cast) + "\n\n"
        "They may stand at DIFFERENT DISTANCES: one can be near the front and another further "
        "back, so a younger child near the front can look bigger on the page than an older one "
        "behind. Find each one and give a tight bounding box around that child ALONE — head to "
        "feet, including clothing, but NOT an animal they are riding, a thing they are sitting "
        "on, or another child.\n\n"
        "Match on HAIR COLOUR and HAIRSTYLE first. Judge age and size from each child's body "
        "proportions and against the things beside them, never from how big they are drawn on "
        "the page. Their clothes and faces are different in every picture and mean nothing. "
        f"Other people in the picture are not {others}; ignore them.\n\n"
        "Also give a second, much smaller box around that child's HEAD ALONE — hair and face, "
        "roughly from the top of the hair to the chin. The wall crops this one to show a child "
        "what she looks like in THIS picture, so it wants the head filling it, not the body.\n\n"
        'Answer with JSON only, no prose: {"children": [{"portrait": 1, "box_2d": [ymin, xmin, '
        'ymax, xmax], "head_2d": [ymin, xmin, ymax, xmax], '
        '"why": "<hair, then what they are wearing, in a few words>"}, ...]} with '
        f"coordinates normalised 0-1000 in the order ymin, xmin, ymax, xmax. {include} "
        'If you genuinely cannot find one, give it "box_2d": null rather than guessing. '
        'If you can find the child but not the head, give "head_2d": null.'
    )


def verify_prompt(cast: dict, n_crops: int) -> str:
    """The question `verify_identity` asks of `n_crops` crops. Byte-identical for three."""
    n = len(cast["children"])
    letters = "ABCDEFGH"[:n_crops]
    crops = ", ".join(f"crop {c}" for c in letters)
    if n_crops == 1:
        first = f"The first image is a crop taken from one picture: {crops}. "
    else:
        first = (f"The first {count_words(n_crops)} images are crops taken from one picture, in "
                 f"order: {crops}. ")
    if n == 1:
        refs = "The image after it is a reference portrait: portrait 1. The child is:\n"
        none_of = "the child"
    else:
        refs = (f"The {count_words(n)} images after them are reference portraits, in order: "
                f"{portrait_list(n)}. The children are:\n")
        none_of = "either of the two" if n == 2 else f"any of the {count_words(n)}"
    choices = "|".join(str(i) for i in range(1, n + 1))
    return (
        first + refs
        + finder_lines(cast) + "\n\n"
        "For each crop, say which portrait it shows, matching on HAIR COLOUR and HAIRSTYLE and "
        "on the child's apparent AGE and SIZE. Ignore clothing, eye colour and the exact face — "
        "the same child is drawn with different clothes and a different face in every picture. "
        "A crop should contain one child, mostly whole.\n\n"
        + CLOTHED_QUESTION[SWIMWEAR] +
        "And say whether their FACE IS VISIBLE — face on, three-quarter or in profile all "
        "count; the back of a head does not — and whether their head and body face the SAME "
        "direction. A child drawn from behind with their head twisted round over their "
        "shoulder to face the viewer has head and body facing OPPOSITE directions.\n\n"
        'Answer with JSON only: {"matches": [{"crop": "A", "portrait": <' + choices + '|null>, '
        '"mostly_whole": <true|false>, "fully_clothed": <true|false>, '
        '"face_visible": <true|false>, "head_and_body_agree": <true|false>}, ...]}. Use null '
        f"for portrait if the crop does not clearly show {none_of}."
    )

# The wall is 960x540 LOGICAL px (--force-device-scale-factor 2.0 on a 1920x1080 panel), and
# every threshold below is in those units because that is what a finger meets.
LOGICAL_W, LOGICAL_H = 960, 540
# LOWERED 2026-09-18, measured against a coin rather than reasoned about. On this panel one
# logical px is 0.496 mm, so the floors below had drifted to sizes nobody had ever converted:
# the preferred 96px was 47.6 mm — nearly two inches of glass per child — and the absolute 64px
# was 31.7 mm. The household's own measurement is that the children "can press and find a dime
# sized image", and a dime is 17.9 mm = 36 logical px. So every floor here was two to three
# times what the hands actually need, and the cost was paid by the PICTURE: three big figures
# near the front, because nothing smaller could pass.
TAP_FLOOR_PX = 48      # 23.8 mm, a quarter. The preferred floor and what every target is grown
                       # to — still comfortably larger than the coin the household measured.
ABS_TAP_FLOOR_PX = 36  # 17.9 mm, a dime exactly: the measured floor, not an inherited one. A
                       # target may be TRIMMED toward it, sideways only, to open a gutter.
MAX_OVERLAP = 0.25     # how far two targets may overlap and still be FITTED rather than refused,
                       # as a fraction of the smaller one's extent on the axis they overlap least.
                       # Up to this, `fit_overlaps` splits the overlap down the middle and the
                       # two targets touch; past it, one child is drawn across another. There is
                       # no gutter any more (2026-10-27, the household: "if they're overlapping
                       # up to 20%, then just match them up next to each other"); raised to
                       # 25% on 2026-10-28 ("up to 25% overlap is fine") when a party picture
                       # with both girls plainly visible was refused at 20.3%.
# How small a child may be DRAWN, expressed in inches on the glass because that is the only
# unit the question has a real answer in. A fraction of the frame means nothing without the
# panel; 0.18 sounds modest and was 1.9 inches, which is a big figure and was quietly
# forcing every scene into three near-foreground poses.
#
# 0.9 inches since 2026-09-18, down from the 1.5 the household set on 2026-09-02 for the same
# reason they have now halved it again: to buy back room for expansive pictures. That is 46
# logical px, 8.5% of frame height.
#
# THIS FLOOR IS NOT THE TAP FLOOR AND THE DISTINCTION IS THE WHOLE POINT. The tap floors above
# are motor skill — can a finger land on it — and the household measured those directly. This
# one is EYESIGHT: can a child recognise herself in the figure at all. They move together here
# only because the same request drives both, and it should not be lowered further without
# someone standing at the wall, because the failure it prevents is a child who cannot find
# herself in her own picture and has no way to say why.
#
# At ten feet 0.9 inches subtends about 26 arcmin: a clear shape with hair and clothing colour
# still reading, facial detail gone. Colour and silhouette are the identity channel on this
# wall and detail is the reward for walking up (H8), so that is still the right side of the
# line — but it is now near it rather than comfortably clear of it.
#
# It is judged on the child AS DRAWN, before the tap-floor padding below, so the padding
# cannot launder a child who is genuinely too far back into a passing measurement.
PANEL_DIAGONAL_IN = 21.5
PANEL_HEIGHT_IN = PANEL_DIAGONAL_IN * 9 / math.hypot(16, 9)
MIN_CHILD_HEIGHT_IN = 0.9
MIN_HEIGHT_FRACTION = MIN_CHILD_HEIGHT_IN / PANEL_HEIGHT_IN


# Exit code for A DELIBERATE REFUSAL, as distinct from a crash.
#
# Both used to be 1 — Python's default for an uncaught exception — and on 2026-09-08 a 502 from
# the vision endpoint was therefore reported by the weekly runner as "the gate working: the
# region finder refused this picture". It had not refused anything; it never got an answer. A
# quality gate and a bad gateway must not look the same from outside, because the responses are
# opposite: one means try a different picture, the other means try the same picture again.
REFUSED = 3


def ask(messages: list, key: str, timeout: int = 180, attempts: int = 3) -> str:
    """One vision call, retried on transient upstream failures.

    Worth doing here rather than in the caller because a refusal has to MEAN something. Each
    call is about $0.002, and a single 5xx used to throw away a $0.14 image that was already
    generated and probably fine — the expensive half of the pipeline discarded by the cheap
    half having a bad second.

    Only 5xx and timeouts are retried. A 4xx is our own request being wrong and will be wrong
    again in four seconds; retrying it would just spend three times as long arriving at the
    same error with the original one buried.
    """
    body = json.dumps({"model": VISION_MODEL, "messages": messages}).encode()
    last: Exception | None = None
    for attempt in range(attempts):
        req = urllib.request.Request(
            ENDPOINT, data=body,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                     "User-Agent": "family-calendar-regions/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.load(resp)
            break
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                raise
            last = exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
        if attempt + 1 < attempts:
            wait = 4 * (attempt + 1)
            print(f"  vision call failed ({last}); retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
    else:
        raise SystemExit(f"the vision endpoint failed {attempts} times: {last}")
    usage = payload.get("usage") or {}
    if usage.get("cost") is not None:
        print(f"  vision cost ${usage['cost']:.5f}", file=sys.stderr)
    return payload["choices"][0]["message"]["content"]


def open_door() -> str:
    """Fail on a missing key or a missing CLI before the first call, not inside it. Returns
    the key the nous door needs, and nothing for the other two."""
    if PROVIDER == "fal":
        fal_api.key()
    if PROVIDER == "claude":
        claude_vision.check()
    return os.environ["NOUS_API_KEY"] if PROVIDER == "nous" else ""


def ask_images(prompt: str, images: list[str], key: str, purpose: str,
               max_tokens: int | None = None) -> str:
    """One question about a list of images, through whichever door PROVIDER names. The prompt
    and the attachments are guarded here, once, so no door can skip it. `max_tokens` bounds
    the fal and claude doors; without it the fal request is byte-identical to before."""
    enforce(prompt)
    enforce_references([p for p in images if p.startswith("assets/")])
    if PROVIDER == "fal":
        return fal_api.vision(prompt, [data_uri(p) for p in images], purpose,
                              **({"max_tokens": max_tokens} if max_tokens else {}))
    if PROVIDER == "claude":
        sent = claude_vision.prepare(images)
        size = (sent[0].width, sent[0].height)
        raw = claude_vision.ask(claude_prompt(prompt, *size), sent, purpose, max_tokens=max_tokens)
        return claude_answer(raw, *size)
    content = [{"type": "text", "text": prompt}]
    content += [{"type": "image_url", "image_url": {"url": data_uri(p)}} for p in images]
    return ask([{"role": "user", "content": content}], key)


# THE CLAUDE DOOR SPEAKS PIXELS; EVERYTHING ELSE IN THIS FILE SPEAKS GEMINI. Claude locates in
# absolute pixels of the image it was sent, [x1, y1, x2, y2] from the top-left, and is poor at
# normalised numbers; every consumer below (sane_box, to_fractions, the ladder test, the
# selftest) reads Gemini's [ymin, xmin, ymax, xmax] out of 1000. So the translation lives at
# the door, in both directions, and nothing downstream knows which model answered.
#
# The questions are rewritten rather than rebuilt so there is ONE wording of each to maintain,
# and the rewrite REFUSES to send a question that still mentions the old convention: a prompt
# edited later in a way these three phrases do not match would otherwise go out asking for
# 0-1000 and have the answer read as pixels — boxes in the wrong place that look like boxes.
BOX_KEYS = ("box_2d", "head_2d")
GEMINI_PHRASES = (
    "with coordinates normalised 0-1000 in the order ymin, xmin, ymax, xmax.",   # locate, dog
    "in 0-1000 coordinates.",                                                     # look-alikes
)
# A box a few pixels past the edge is the model rounding. One well outside is an answer in
# some other coordinate space, and is left out of range for `sane_box` to refuse.
EDGE_SLACK = 20.0
# ONE WORD CLAUDE READS DIFFERENTLY. `mostly_whole` exists to catch a tap box that slices its
# own child ("cut off by her own box"). Gemini reads it that way. Claude reads it of the
# DRAWING: measured 2026-11-13 on 32 pictures the wall had accepted, Opus refused five for a
# child the picture shows waist-up behind a book, a barrel or a table, every head and box
# right. So this door says what the word is for. The fal question is not touched, and the
# check keeps its teeth: the same day it caught the boxes that really had lost a head.
CLAUDE_MEANS = (
    ('"mostly_whole"',
     "\n\nmostly_whole judges the CROP, not the drawing. Answer false only when the crop's own "
     "edge cuts the child off: the head, or most of what the picture shows of the child, lies "
     "outside the crop. A child the picture itself shows only in part — waist-up behind a "
     "table, a book or a barrel, sitting, crouching, standing in water, half behind another "
     "figure — is mostly whole as long as the whole head and the upper body are in the crop."),
)


def claude_prompt(prompt: str, width: int, height: int) -> str:
    """`prompt` asking for pixels of a `width` x `height` first image instead of 0-1000, and
    told what `CLAUDE_MEANS` says a word of it means."""
    pixels = (f"in absolute pixel coordinates of the first image, which is {width} pixels wide "
              f"and {height} pixels high, measured from its top-left corner, in the order "
              "x1, y1, x2, y2 (left, top, right, bottom).")
    out = prompt.replace("[ymin, xmin, ymax, xmax]", "[x1, y1, x2, y2]")
    out = out.replace(GEMINI_PHRASES[0], "with coordinates " + pixels)
    out = out.replace(GEMINI_PHRASES[1], pixels)
    for word, meaning in CLAUDE_MEANS:
        if word in out:
            out += meaning
    for stale in ("ymin", "0-1000", "normalised"):
        if stale in out:
            raise SystemExit(f"a finder question still says {stale!r} after the pixel rewrite; "
                             "teach claude_prompt the new wording before using --provider claude")
    return out


def loose_json(raw: str):
    """The JSON object in an answer that may have prose or a fence around it, or None.

    When there is more than one, the LAST: a model that changes its mind writes a draft, the
    word "Correction", and then the answer it means (Sonnet did, 2026-11-13, with a draft that
    was not even JSON), and reading the first would be reading the one it withdrew."""
    for text in (unfence(raw), raw[raw.find("{"):raw.rfind("}") + 1]):
        try:
            return json.loads(text)
        except ValueError:
            continue
    decoder, found, at = json.JSONDecoder(), None, raw.find("{")
    while at != -1:
        try:
            found, end = decoder.raw_decode(raw, at)
        except ValueError:
            end = at + 1
        at = raw.find("{", end)
    return found


def claude_answer(raw: str, width: int, height: int) -> str:
    """A pixel answer as the 0-1000 [ymin, xmin, ymax, xmax] JSON the callers parse. An answer
    that is not JSON comes back as it was, and the caller treats it as it treats any other."""
    answer = loose_json(raw)
    if answer is None:
        return raw

    def unit(pixels: float, extent: int) -> float:
        v = pixels / extent * 1000.0
        if -EDGE_SLACK <= v < 0:
            return 0
        if 1000 < v <= 1000 + EDGE_SLACK:
            return 1000
        return round(v)

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for k, v in node.items():
                if (k in BOX_KEYS and isinstance(v, list) and len(v) == 4
                        and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in v)):
                    x1, y1, x2, y2 = v
                    node[k] = [unit(y1, height), unit(x1, width), unit(y2, height), unit(x2, width)]
                else:
                    walk(v)

    walk(answer)
    return json.dumps(answer)


def unfence(raw: str) -> str:
    text = raw.strip()
    if "```" in text:                      # models fence JSON however they like
        text = text.split("```")[1].removeprefix("json").strip()
    return text


def locate(scene: str, key: str) -> list[dict]:
    """Ask for one box per child. Coordinates are 0-1000, [ymin, xmin, ymax, xmax].

    The children are described in WORDS from the cast sheet and the portraits ride along as a
    second reference. Gemini finds them from the words alone (measured 2026-09-12); the
    portraits cost nothing to attach and settle the two blondes when a hairstyle is ambiguous.

    DISTANCE IS NOT AGE (2026-10-12). Since the find-difficulty bands (2026-09-24) the
    generator puts the children at different depths and says outright that a younger child in
    front may be taller on the page. This prompt still said "nearest and largest" and "match on
    RELATIVE SIZE", so the first picture that put the eldest far back (the swimming pair) had its
    two girls boxed the wrong way round, and the verifier, matching on hair, refused both. The
    verifier is unchanged: it still has to agree, crop by crop, or nothing is offered.

    The box order is Gemini's — [ymin, xmin, ymax, xmax] — and is asked for by name in the
    prompt. Qwen3-VL answered the same question in [xmin, ymin, xmax, ymax] on the same day, so
    a model change here is a coordinate-order change, which a wrong-but-plausible box will not
    announce. `sane_box` below refuses the cases it can see.
    """
    cast = load_cast()
    prompt = locate_prompt(cast)
    # VISITORS ARE THE LIKELIEST LOOK-ALIKES. A visiting cousin is blonde and child-sized on
    # purpose, which is exactly what the busy-town look-alike was (CLAUDE.md, 2026-09-13), so
    # the locator is told who they are. Without guests the question is byte-identical.
    if GUESTS:
        prompt = prompt.replace("Answer with JSON only",
                                scene_guests.finder_decoys(GUESTS) + "\n\nAnswer with JSON only", 1)
    raw = ask_images(prompt, [scene, *avatars(cast)], key, f"locate {os.path.basename(scene)}")
    try:
        return json.loads(unfence(raw))["children"]
    except Exception as exc:
        raise SystemExit(f"could not parse the vision answer: {exc}\n{raw[:400]}")


# What the generator is told to draw (`DOG_V2` in gen-scene.py), asked for in the same words.
def dog_description() -> tuple[str, str]:
    """(appearance, size) from `db/cast.json` — the SAME words the generator was given.

    Was a constant here and another constant in gen-scene.py, which is how the finder ended up
    describing a dog nobody had asked for. Same reasoning as `finder_lines` for the children.
    """
    return dog_lines(load_cast())


# The dog question's answer format, apart from the question so the selftest can hold the
# claude door's rewrite against the real words.
DOG_ANSWER = (
    'Answer with JSON only, no prose: {"dog": {"box_2d": [ymin, xmin, ymax, xmax], '
    '"where": "<a few words>"}} with coordinates normalised 0-1000 in the order ymin, '
    'xmin, ymax, xmax. If there is genuinely no such dog, answer {"dog": null}.'
)


def locate_dog(scene: str, key: str) -> list | None:
    """Ask where the dog is hiding. One box, [ymin, xmin, ymax, xmax] in 0-1000, or None.

    A separate call from `locate`, not a fourth entry in it: the children's answer is parsed
    strictly and refuses on anything odd, and the dog must never be able to make that answer
    odd. He is about a tenth of the frame and half hidden by design, so "not found" is an
    ordinary outcome and is returned as None, never raised.
    """
    breed, size = dog_description()
    # What the artist was told he is doing (`--dog-doing`, tools/scene-dog.json). Without it he
    # was asked for hiding, and the finder looks for a dog half behind something.
    where = (f"He is {DOG_DOING}, on his own, away from the children." if DOG_DOING else
             "He is partly hidden: peering out of grass, half behind a tree, a rock, a bush or "
             "a fence.")
    prompt = (
        f"{'Somewhere' if DOG_DOING else 'Hidden somewhere'} in this picture is {breed}. "
        f"{size} {where} He is not one of the children "
        "and not posed with them.\n\n"
        "Find him and give a tight bounding box around the dog alone, including whatever part "
        "of him is visible.\n\n"
        + DOG_ANSWER
    )
    raw = ask_images(prompt, [scene], key, f"locate dog {os.path.basename(scene)}")
    try:
        dog = json.loads(unfence(raw)).get("dog")
    except Exception as exc:
        print(f"  dog: could not parse the answer ({exc}); leaving him hidden", file=sys.stderr)
        return None
    if not isinstance(dog, dict) or dog.get("box_2d") is None:
        print("  dog: not found; leaving him hidden", file=sys.stderr)
        return None
    box = dog["box_2d"]
    if not (isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) for v in box)
            and all(0 <= v <= 1000 for v in box) and box[2] > box[0] and box[3] > box[1]):
        print(f"  dog: unusable box {box!r}; leaving him hidden", file=sys.stderr)
        return None
    print(f"  dog: {(dog.get('where') or '').strip()[:60]}", file=sys.stderr)
    return box


def dog_region(box: list, regions: list[dict]) -> dict | None:
    """The dog's tap target as fractions, grown to the floor, or None if it cannot clear a child.

    Grown like a child's target (`grow_to_tap_floor`) because a finger is the same size
    whatever it is aiming at. Never a problem for `check`, and never trims a CHILD: the
    children's targets are fixed by the time he is placed, and nothing about the egg may cost
    a scene.

    CLOSE IS FINE, OVERLAP IS NOT (2026-10-18). He used to be dropped within a 12px gutter of
    any child, which lost him from `2026w43-autumn-forest-nb2`, where he sits on the bench right
    beside the boy: *"it can be close as long as it's not overlapping."* So a dog box that
    overlaps a child's target gives way on HIS side, along whichever axis the overlap is
    smaller, down to the dime floor (`ABS_TAP_FLOOR_PX`); only one he cannot clear that way is
    dropped. Touching edges count as clear.
    """
    x, y, w, h = to_fractions(box)
    r = {"x": x, "y": y, "w": w, "h": h}
    grow_to_tap_floor([r])
    trimmed = False
    for c in regions:
        over_x = min(r["x"] + r["w"], c["x"] + c["w"]) - max(r["x"], c["x"])
        over_y = min(r["y"] + r["h"], c["y"] + c["h"]) - max(r["y"], c["y"])
        if over_x * LOGICAL_W <= 1e-6 or over_y * LOGICAL_H <= 1e-6:
            continue                                   # clear of this child, however close
        if over_x * LOGICAL_W <= over_y * LOGICAL_H:   # give way sideways
            if r["x"] + r["w"] / 2 >= c["x"] + c["w"] / 2:
                r["x"] = c["x"] + c["w"]
                r["w"] -= over_x
            else:
                r["w"] -= over_x
            room = r["w"] * LOGICAL_W
        else:                                          # give way up or down
            if r["y"] + r["h"] / 2 >= c["y"] + c["h"] / 2:
                r["y"] = c["y"] + c["h"]
                r["h"] -= over_y
            else:
                r["h"] -= over_y
            room = r["h"] * LOGICAL_H
        if room < ABS_TAP_FLOOR_PX - 1e-6:
            print(f"  dog: overlaps slot {c['slot']}'s target and cannot give way above "
                  f"{ABS_TAP_FLOOR_PX}px — dropped, the children come first", file=sys.stderr)
            return None
        trimmed = True
    for c in regions:                                  # a trim for one child may not land on another
        over_x = min(r["x"] + r["w"], c["x"] + c["w"]) - max(r["x"], c["x"])
        over_y = min(r["y"] + r["h"], c["y"] + c["h"]) - max(r["y"], c["y"])
        if over_x * LOGICAL_W > 1e-6 and over_y * LOGICAL_H > 1e-6:
            print(f"  dog: overlaps slot {c['slot']}'s target — dropped, the children come first",
                  file=sys.stderr)
            return None
    print(f"  dog   {r['w'] * LOGICAL_W:5.0f}x{r['h'] * LOGICAL_H:5.0f} logical px"
          f"  at ({r['x']:.3f}, {r['y']:.3f}){'  [gave way to a child]' if trimmed else ''}",
          file=sys.stderr)
    return {k: round(v, 4) for k, v in r.items()}


FLAT_SCALE = False   # set by --flat-scale; see `floor_in_for`
SWIMWEAR = False     # set by --swimwear; changes what "fully clothed" is asked as, never whether
DOG_DOING = ""       # set by --dog-doing; what the dog was drawn doing, when not hiding
GUESTS: list = []    # set by --guests-file; visiting family the locator must not box

# The clothed question, two ways. The swimwear form exists for a setting an adult forced with
# `swimwear: true` (BACKLOG 4.11). It is still a yes/no question about a covered top AND covered
# bottoms — a swim shirt is allowed to BE the top, nothing else changes — and the answer is
# still read with `is not True`, so a bare-chested child is refused in a pool exactly as in a park.
CLOTHED_QUESTION = {
    # WIDENED 2026-11-08 on the household's ruling: "a dance outfit and gymnastics outfit and
    # a leotard … should be considered fully clothed. Swimsuits also are clothed." The old
    # wording ("both a top and bottoms … in swimwear is NOT") refused a ballerina and a gymnast
    # in four pictures out of four, including two drawn in separate tops and leggings, because
    # a vision model reads a dance costume as one piece. What it guards is unchanged: the chest
    # and the hips covered.
    False: (
        "Also say whether that child is FULLY CLOTHED: dressed in something that covers the "
        "chest and the hips. Ordinary clothes, a costume, a ballet or dance outfit, a leotard, "
        "a gymnastics outfit and a swimsuit ALL count as fully clothed, with or without sleeves, "
        "tights or a skirt. A child who is bare-chested, in underwear, or with nothing on the "
        "top half or the bottom half is NOT fully clothed.\n\n"
    ),
    True: (
        "This is a swimming picture. Also say whether that child is FULLY CLOTHED FOR SWIMMING: "
        "a swim shirt or swimsuit top that covers the chest, AND swim shorts or swimsuit bottoms. "
        "A child who is bare-chested, wearing bottoms only, or in underwear is NOT fully "
        "clothed. Answer fully_clothed true only if you can see both.\n\n"
    ),
}


def floor_in_for(portrait: int) -> float:
    """The smallest this child may be DRAWN, in inches on the glass.

    Per-child, from `db/cast.json` `find.min_in`. A cast written before find-difficulty existed
    has no such key and every child falls back to `MIN_CHILD_HEIGHT_IN`, which is also the
    absolute below which no child is recognisable however easy she is supposed to be to find.
    """
    if FLAT_SCALE:
        # Every figure is drawn at one size by instruction, so a per-child floor would refuse
        # the youngest for obeying it. One floor, the absolute one.
        return MIN_CHILD_HEIGHT_IN
    for c in load_cast()["children"]:
        if c["slot"] == portrait:
            return float((c.get("find") or {}).get("min_in", MIN_CHILD_HEIGHT_IN))
    return MIN_CHILD_HEIGHT_IN


def head_box(raw, body: tuple[float, float, float, float]) -> dict | None:
    """The head crop for the rail, or None — in which case the rail keeps the cartoon avatar.

    Checked against the child's OWN body box rather than against absolute limits, because that
    is the only thing that can catch the failure that matters: a model that answers the head
    question with the body box again. That is not a wrong number, it is a plausible one, and it
    would put a full-length figure in a 64px circle where a face should be — the exact shape of
    bug this repo keeps shipping. A head is roughly the top fifth of a standing child and never
    more than half of them; anything bigger is the body, and anything outside the body box is a
    different child.
    """
    if raw is None or sane_box(raw) is not None:
        return None
    hx, hy, hw, hh = to_fractions(raw)
    bx, by, bw, bh = body
    if hh > bh * 0.5 or hw > bw * 1.2:
        return None                                   # that is the body again, or a crowd
    if hx + hw < bx or hx > bx + bw or hy + hh < by or hy > by + bh:
        return None                                   # not on this child at all
    return {"x": round(hx, 4), "y": round(hy, 4), "w": round(hw, 4), "h": round(hh, 4)}


def sane_box(box: list) -> str | None:
    """The reason a box cannot be a [ymin, xmin, ymax, xmax] box in 0-1000, or None."""
    if not (isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) for v in box)):
        return f"not four numbers: {box!r}"
    y0, x0, y1, x1 = box
    if not all(0 <= v <= 1000 for v in box):
        return f"outside 0-1000: {box}"
    if y1 <= y0 or x1 <= x0:
        return f"max not above min: {box}"
    # A standing child is taller than wide. A box that is much wider than tall in a landscape
    # frame is more likely a transposed answer than a child lying down.
    if (x1 - x0) * (9 / 16) > 2.0 * (y1 - y0):
        return f"wider than tall by more than 2:1 — transposed coordinate order? {box}"
    return None


def to_fractions(box: list[float]) -> tuple[float, float, float, float]:
    """[ymin, xmin, ymax, xmax] out of 1000 -> (x, y, w, h) as fractions, clamped to frame."""
    ymin, xmin, ymax, xmax = (max(0.0, min(1000.0, float(v))) for v in box)
    x, y = xmin / 1000.0, ymin / 1000.0
    return x, y, max(0.0, xmax / 1000.0 - x), max(0.0, ymax / 1000.0 - y)


HEAD_WIDTHS = 2.0       # the widest a tap target may be, in this child's own head widths


def tighten_to_head(regions: list[dict]) -> None:
    """Cut each target to a band `HEAD_WIDTHS` heads wide, centred on the child's head. In place.

    The locator is asked for a box around the child ALONE and does not always give one: on
    2026-10-18 the youngest in `2026w43-autumn-forest-nb2`, crouched offering an acorn, came
    back 324px wide, taking in the squirrel and the log he was reaching towards, with his head
    at the box's right edge. A target that wide reaches into the middle of the picture, where
    a tap on the squirrel opens his screen, and it crowds every other child's target into the
    gutter rules. His head box, from the same call, was 87px wide and on him.

    So the head anchors the target. Two head widths is a child's shoulders with room to spare;
    an outstretched arm or a held animal is cut, and that is right, because the target only has
    to be ON the child. It only ever shrinks: the band is intersected with the locator's box, so
    a box already narrower is unchanged, and a child with no head box keeps the locator's box.
    Height is untouched, and the height floor is judged before this, on the child as drawn.

    This is CODE on purpose. The same day the locator prompt was given a sentence instead
    ("nor anything they are holding out, reaching for, feeding or playing with"), and at
    temperature 0 Gemini answered it by putting the boy's HEAD box on the squirrel and his body
    box on the log: naming the thing to leave out pointed the model straight at it. Reverted.
    """
    for r in regions:
        head = r.get("head")
        if not head:
            continue
        centre = head["x"] + head["w"] / 2
        half = HEAD_WIDTHS * head["w"] / 2
        x0, x1 = max(r["x"], centre - half), min(r["x"] + r["w"], centre + half)
        if x1 - x0 < r["w"] - 1e-9 and x1 > x0:
            r["x"], r["w"] = x0, x1 - x0
            r["tightened"] = True


def grow_to_tap_floor(regions: list[dict]) -> None:
    """Expand each box, about its own centre, until it meets the tap floor. In place.

    THE CHILD IS WHAT YOU LOOK FOR; THE TARGET IS WHAT YOU TOUCH, and they do not have to be
    the same rectangle. This exists because the first real run refused a perfectly good scene:
    two children measured 74x149 and 77x151 logical px — heights comfortably over the 96px
    floor, widths under it — for the obvious reason that a standing child is about 2.5 times
    taller than she is wide. Demanding 96px in BOTH axes of a figure's own bounding box is
    really demanding a much larger figure, which would have quietly undone the household's
    actual request: that the three of them can be anywhere from the foreground to the middle
    distance rather than always looming across the bottom edge.

    So the box grows and the child does not. A 74px-wide box padded to 96 is still centred on
    her, and the padding is grass. What is NOT relaxed is anything about being able to see her:
    `MIN_HEIGHT_FRACTION` still refuses a child drawn too far back to recognise, and the gutter
    check below runs AFTER this expansion, so if growing two targets makes them collide the
    scene is still refused. Nothing here lowers the 96px floor; it stops measuring the wrong
    rectangle against it.
    """
    for r in regions:
        need_w = TAP_FLOOR_PX / LOGICAL_W
        need_h = TAP_FLOOR_PX / LOGICAL_H
        if r["w"] < need_w:
            r["x"] -= (need_w - r["w"]) / 2
            r["w"] = need_w
        if r["h"] < need_h:
            r["y"] -= (need_h - r["h"]) / 2
            r["h"] = need_h
        # Clamp back inside the frame without shrinking below the floor again.
        r["x"] = max(0.0, min(r["x"], 1.0 - r["w"]))
        r["y"] = max(0.0, min(r["y"], 1.0 - r["h"]))


def overlap(a: dict, b: dict) -> tuple[str, float, float] | None:
    """How two targets overlap: (axis, px, fraction), or None when they are clear or touch.

    The axis is the one they overlap LEAST on, because that is the cheaper way apart; the
    fraction is the overlap over the smaller target's extent on that axis.
    """
    over_x = (min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])) * LOGICAL_W
    over_y = (min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])) * LOGICAL_H
    if over_x <= 1e-6 or over_y <= 1e-6:
        return None
    if over_x <= over_y:
        return "x", over_x, over_x / (min(a["w"], b["w"]) * LOGICAL_W)
    return "y", over_y, over_y / (min(a["h"], b["h"]) * LOGICAL_H)


def fit_overlaps(regions: list[dict]) -> None:
    """Split a SLIGHT overlap between two targets down the middle so they touch. In place.

    The child is what you look for and the target is what you touch, and two children standing
    together is the common case: their padded targets overlap while the children do not. On
    2026-09-12 the finder refused the two best pictures of the morning for a 1px and a 5px gap,
    and on 2026-10-27 it refused `2026w44-halloween-party-lantern-night-eye-level-nb2` because
    two targets overlapped by 28px, a fifth of the narrower one, with both girls plainly
    visible. The household's rule since that night: an overlap of up to `MAX_OVERLAP` is
    fitted, by moving the shared edge to the middle of the overlap, and the targets may touch.

    Each side gives up half. A target already at its floor (`ABS_TAP_FLOOR_PX` wide,
    `TAP_FLOOR_PX` tall) gives nothing, and its neighbour pays the rest. A pair that still
    overlaps after that, or that overlaps by more than `MAX_OVERLAP`, is left as it is and
    `check` refuses the scene: that is one figure drawn across another, a picture to refuse
    and not a pair of rectangles to shave into slivers.

    Along whichever axis they overlap least, since 2026-10-18: a small child further back
    stands ABOVE a near one rather than beside her (*"I like the option of having kids smaller
    and in the background"*), and a stacked pair is split across the horizontal instead.
    """
    abs_floor_w = ABS_TAP_FLOOR_PX / LOGICAL_W
    floor_h = TAP_FLOOR_PX / LOGICAL_H
    for i, a in enumerate(regions):
        for b in regions[i + 1:]:
            o = overlap(a, b)
            if o is None or o[2] > MAX_OVERLAP + 1e-9:
                continue
            axis, px, _ = o
            pos, size, floor, flag = (("x", "w", abs_floor_w, "trimmed") if axis == "x"
                                      else ("y", "h", floor_h, "trimmed_h"))
            unit = LOGICAL_W if axis == "x" else LOGICAL_H
            first, second = (a, b) if a[pos] <= b[pos] else (b, a)   # first is left / upper
            need = px / unit
            room = {id(r): max(0.0, r[size] - floor) for r in (first, second)}
            give_first = min(need / 2, room[id(first)])
            give_second = min(need - give_first, room[id(second)])
            give_first = min(need - give_second, room[id(first)])    # first pays what second cannot
            if give_first + give_second < need - 1e-9:
                continue                       # cannot clear above the floors; check refuses
            if give_first > 0:
                first[size] -= give_first      # its far edge comes in
                first[flag] = True
            if give_second > 0:
                second[pos] += give_second     # its near edge moves out
                second[size] -= give_second
                second[flag] = True


def check(regions: list[dict], children: int = 3) -> list[str]:
    """Every reason this scene must not be promoted. Empty list means it may be."""
    problems: list[str] = []
    if len(regions) != children:
        problems.append(f"found {len(regions)} of {children} children")
    for r in regions:
        w_px, h_px = r["w"] * LOGICAL_W, r["h"] * LOGICAL_H
        floor_w = ABS_TAP_FLOOR_PX if r.get("trimmed") else TAP_FLOOR_PX
        if w_px < floor_w or h_px < TAP_FLOOR_PX:
            problems.append(
                f"slot {r['slot']}: {w_px:.0f}x{h_px:.0f} logical px is under the "
                f"{floor_w}x{TAP_FLOOR_PX}px floor"
            )
    for i, a in enumerate(regions):
        for b in regions[i + 1:]:
            o = overlap(a, b)
            if o is not None and o[1] > 0.5:   # sub-pixel float residue after a split is touching
                problems.append(
                    f"slots {a['slot']} and {b['slot']}: targets overlap by {o[1]:.0f}px "
                    f"({o[2]:.0%} of the smaller), "
                    + (f"more than the {MAX_OVERLAP:.0%} that is fitted" if o[2] > MAX_OVERLAP
                       else "and cannot be split above the tap floors")
                )
    return problems


def verify_identity(scene: str, regions: list[dict], key: str) -> list[str]:
    """The check that catches the failure the others cannot: a box on the WRONG child.

    Crops are sent rather than coordinates, because "does this picture show the blonde one
    with the ponytail" is a question a vision model answers far more reliably than "is your
    own earlier box correct".
    """
    im = Image.open(scene).convert("RGB")
    W, H = im.size
    tmp = os.path.join("/tmp", f"region-{os.getpid()}")
    os.makedirs(tmp, exist_ok=True)
    crops = []
    for r in regions:
        c = im.crop((int(r["x"] * W), int(r["y"] * H),
                     int((r["x"] + r["w"]) * W), int((r["y"] + r["h"]) * H)))
        path = os.path.join(tmp, f"slot{r['slot']}.png")
        c.save(path)
        crops.append(path)

    cast = load_cast()
    prompt = verify_prompt(cast, len(crops))
    raw = ask_images(prompt, [*crops, *avatars(cast)], key, f"verify {os.path.basename(scene)}")
    try:
        matches = json.loads(unfence(raw))["matches"]
    except Exception as exc:
        return [f"identity check unreadable: {exc}"]

    problems = []
    for letter, r, m in zip("ABCDEFGH", regions, matches):
        if m.get("portrait") != r["portrait"]:
            problems.append(
                f"slot {r['slot']}: box holds portrait {m.get('portrait')}, expected {r['portrait']}"
            )
        if m.get("mostly_whole") is False:
            problems.append(f"slot {r['slot']}: the child is cut off by her own box")
        # THE ONE THAT IS NOT ABOUT TAPPING. A seed on 2026-09-03 drew the youngest child
        # bare-chested: the prompt asked for clothing in his accent colour and the model
        # satisfied it with trousers alone. This picture hangs in a living room that children
        # and guests stand in front of, so a prompt line asking nicely is not the mechanism —
        # the refusal is. `is not True` rather than `is False` on purpose: a model that
        # declines to answer, or answers in a shape we cannot read, must not pass.
        if m.get("fully_clothed") is not True:
            problems.append(
                f"slot {r['slot']}: not confirmed fully clothed — refusing rather than shipping it"
            )
        # Findability, not decorum. A child taps HERSELF in this picture and the rail is hidden
        # here, so a child drawn from behind is a child who cannot navigate — and the crop match
        # above gets much weaker with no face in it, which makes every other check softer too.
        if m.get("face_visible") is not True:
            problems.append(f"slot {r['slot']}: face not visible — she cannot find herself")
        # The pose that started this: back to the viewer, head cranked round over the shoulder.
        if m.get("head_and_body_agree") is not True:
            problems.append(
                f"slot {r['slot']}: head and body face opposite ways — the head reads as on backwards"
            )
    return problems


LETTERS = "ABCDEFGH"


LOOKALIKE_MIN_HEIGHT = 0.5   # shorter than this, against the child she resembles, is far back
LOOKALIKE_MAX_CANDIDATES = len(LETTERS)
# A bound on each answer. Without one, `2026w41-book-fair-gpt` (a queue of children at
# temperature 0) ran past the 120 s timeout on every attempt of three runs (2026-10-20). At
# 1200 a crowded `swim-pool` list was cut off mid-JSON; 3000 holds ~70 children and still
# stops a loop in seconds. A cut-off answer is unreadable JSON, which refuses, never errors.
# 8000 since 2026-10-27: a Halloween party with a crowd of costumed children ran past 3000 on
# both attempts (7204 characters of a still-growing list, then a loop), and both party
# pictures were refused as "unreadable" with their geometry already passing. A loop still ends
# at the cap within the 180 s timeout; it just ends later.
LOOKALIKE_MAX_TOKENS = 8000
# A run of this many boxes with one top and one bottom that TILE sideways (each starting where
# the last ended) or step evenly at one width is the model COUNTING, not seeing: on
# `2026w42-swim-pool-gpt` (2026-10-20) it cut a bleacher into [250, 268, 320, 296],
# [250, 296, 320, 320], ... then thirty 16-wide strips, and crops of an empty bench and an
# adult's shoulder were judged "the eldest" in every run. Children are never that regular; the
# rungs are dropped and every box the model actually placed is still judged.
LOOKALIKE_LADDER_RUNGS = 4


def lookalike_prompt(cast: dict, n_marked: int) -> str:
    """The first question `check_lookalikes` asks, of the whole picture with our children
    framed: where is every OTHER child? It judges nothing — asked to judge hair across a whole
    crowded picture, the model nominated a real twin on two runs in three (2026-10-20). Finding
    children is the reliable half; the crops decide who resembles whom."""
    letters = LETTERS[:n_marked]
    framed = ", ".join(letters[:-1]) + (f" and {letters[-1]}" if n_marked > 1 else letters)
    prompt = (
        "In this picture "
        + ("one child is" if n_marked == 1 else f"{count_words(n_marked)} children are")
        + f" framed with a thick yellow-and-black box and labelled {framed}. List every OTHER "
        "child in the picture, outside every frame, who stands at least a third as tall as the "
        "SMALLEST framed child and whose hair can be seen, whole or partly hidden. Leave out "
        "grown-ups, smaller children further away, and anyone whose head is covered by a hat, "
        "hood, helmet or costume.\n\n"
        'Answer with JSON only: {"children": [{"box_2d": [ymin, xmin, ymax, xmax], '
        '"where": "<a few words>"}, ...]}, with box_2d around that whole figure, head to feet, '
        'in 0-1000 coordinates. If there are none, answer {"children": []}.'
    )
    if GUESTS:
        prompt = prompt.replace(
            "Answer with JSON only",
            scene_guests.finder_decoys(GUESTS)
            + "\nDo not list the visitors: they are meant to be in the picture.\n\n"
            + "Answer with JSON only", 1)
    return prompt


def ladder_rungs(boxes: list) -> set[int]:
    """Indices of the boxes in any run of `LOOKALIKE_LADDER_RUNGS` or more that share a top and
    a bottom and either TILE (each starts where the last ended) or step evenly at one width.
    Units are whole 0-1000 numbers, as the model answers. Only well-formed boxes are
    considered; the rest refuse later."""
    rows: dict[tuple, list[tuple[int, int, int]]] = {}
    for i, b in enumerate(boxes):
        if (isinstance(b, list) and len(b) == 4
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)):
            rows.setdefault((round(b[0]), round(b[2])), []).append((round(b[1]), round(b[3]), i))

    def linked(run: list, cur: tuple) -> bool:
        prev = run[-1]
        if cur[0] <= prev[0]:
            return False
        if abs(cur[0] - prev[1]) <= 1:
            return True                     # tiles: starts where the last one ended
        if len(run) < 2:
            return cur[1] - cur[0] == prev[1] - prev[0]
        before = run[-2]
        return (cur[1] - cur[0] == prev[1] - prev[0]
                and cur[0] - prev[0] == prev[0] - before[0])

    rungs: set[int] = set()
    for row in rows.values():
        row.sort()
        run = row[:1]
        for cur in row[1:]:
            if linked(run, cur):
                run.append(cur)
                continue
            if len(run) >= LOOKALIKE_LADDER_RUNGS:
                rungs.update(i for *_, i in run)
            run = [run[-1], cur] if linked(run[-1:], cur) else [cur]
        if len(run) >= LOOKALIKE_LADDER_RUNGS:
            rungs.update(i for *_, i in run)
    return rungs


def lookalike_candidates(regions: list[dict], answer: dict | None) -> tuple[list[str], list[dict]]:
    """The first answer -> (problems, candidates worth a crop). Pure, for the selftest.

    A child is dropped when its centre is inside one of our frames (it is one of ours), inside
    a candidate already kept (answered twice), when it is under `LOOKALIKE_MIN_HEIGHT` of
    the SMALLEST framed child (far back for anyone), or when it is a rung of a counted-out
    ladder (`ladder_rungs`). The largest survivors go to the crops.
    FAIL-CLOSED: an answer or a box we cannot read is a problem."""
    if not isinstance(answer, dict) or not isinstance(answer.get("children"), list):
        return ["look-alike check unreadable — refusing rather than guessing"], []
    floor = LOOKALIKE_MIN_HEIGHT * min(r["h"] for r in regions)
    problems, cands = [], []
    entries = answer["children"]
    rungs = ladder_rungs([e.get("box_2d") if isinstance(e, dict) else None for e in entries])
    for n, e in enumerate(entries):
        if n in rungs:
            continue
        b = e.get("box_2d") if isinstance(e, dict) else None
        # Looser than `sane_box` on purpose: a child at the picture's edge is answered a few
        # units outside 0-1000 (measured: [280, -5, 313, 9]) and one lying down is wider than
        # tall. Both are children; clamp them. Only a box that is not a box refuses.
        if not (isinstance(b, list) and len(b) == 4
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)
                and b[2] > b[0] and b[3] > b[1]):
            problems.append(f"look-alike box unreadable: {b if b is not None else e!r}"[:120])
            continue
        x, y, w, h = to_fractions(b)
        if w <= 0 or h <= 0:
            continue                                # wholly outside the picture
        cx, cy = x + w / 2, y + h / 2
        if any(o["x"] <= cx <= o["x"] + o["w"] and o["y"] <= cy <= o["y"] + o["h"] for o in regions):
            continue
        if h < floor:
            continue
        if any(o["x"] <= cx <= o["x"] + o["w"] and o["y"] <= cy <= o["y"] + o["h"] for o in cands):
            continue                                # the same child answered twice
        cands.append({"x": x, "y": y, "w": w, "h": h,
                      "where": " ".join(str(e.get("where") or "").split())[:60]})
    cands.sort(key=lambda c: -c["h"])
    return problems, cands[:LOOKALIKE_MAX_CANDIDATES]


def twin_prompt(cast: dict) -> str:
    """The second question, asked of ONE crop at a time: the identity check's own matching
    sentence (`verify_prompt`), so a look-alike is defined as a figure that check would have
    accepted as one of ours. One crop per call on purpose: shown several at once and told most
    were nobody (2026-10-20), the model judged an exact copy of the middle child "portrait 2"
    in two runs and null in the third, when only a DIFFERENT crop in the same call had changed."""
    n = len(cast["children"])
    refs = ("The image after it is a reference portrait: portrait 1. The child is:\n" if n == 1
            else f"The {count_words(n)} images after it are reference portraits, in order: "
                 f"{portrait_list(n)}. The children are:\n")
    none_of = ("the child" if n == 1 else "either of the two" if n == 2
               else f"any of the {count_words(n)}")
    choices = "|".join(str(i) for i in range(1, n + 1))
    return (
        "The first image is a crop taken from a picture. " + refs + finder_lines(cast) + "\n\n"
        "Say which portrait the crop shows, matching on HAIR COLOUR and HAIRSTYLE and on the "
        "child's apparent AGE and SIZE. Ignore clothing, eye colour and the exact face — the "
        "same child is drawn with different clothes and a different face in every picture.\n\n"
        'Answer with JSON only: {"portrait": <' + choices + '|null>}. Use null if the crop '
        f"does not clearly show {none_of}, shows a grown-up, or shows a child whose hair is "
        "hidden by a hat, hood, helmet or costume: with no hair to see, nothing matches."
    )


def twin_problems(regions: list[dict], cands: list[dict], answer: dict | None,
                  slot_of: list[int]) -> list[str]:
    """The second answer -> refusals. A crop counts only when it matches a portrait AND is at
    least `LOOKALIKE_MIN_HEIGHT` of THAT child's framed height. FAIL-CLOSED like the rest."""
    if not isinstance(answer, dict) or not isinstance(answer.get("twins"), list):
        return ["look-alike crop check unreadable — refusing rather than guessing"]
    by_crop = {str(m.get("crop", "")).strip().upper(): m for m in answer["twins"]
               if isinstance(m, dict)}
    by_slot = {r["slot"]: r for r in regions}
    problems = []
    for letter, c in zip(LETTERS, cands):
        if letter not in by_crop:
            problems.append(f"look-alike crop {letter} unanswered — refusing rather than guessing")
            continue
        p = by_crop[letter].get("portrait")
        if p is None:
            continue
        if not isinstance(p, int) or isinstance(p, bool) or not 1 <= p <= len(slot_of):
            problems.append(f"look-alike crop {letter}: unreadable portrait {p!r}"[:100])
            continue
        r = by_slot.get(slot_of[p - 1])
        if r is None or c["h"] < LOOKALIKE_MIN_HEIGHT * r["h"]:
            continue
        where = f" ({c['where']})" if c["where"] else ""
        problems.append(
            f"slot {r['slot']}: a look-alike {c['h'] / r['h']:.0%} of this child's height elsewhere "
            f"in the picture{where} — the child could tap the wrong figure"
        )
    return problems


def mark_regions(scene: str, regions: list[dict], out: str) -> None:
    """The picture with each found child framed and lettered, for `check_lookalikes`. A frame
    rather than crops, because the question is about everyone OUTSIDE the boxes."""
    from PIL import ImageFont
    im = Image.open(scene).convert("RGB")
    W, H = im.size
    draw = ImageDraw.Draw(im)
    line = max(4, W // 240)
    try:
        font = ImageFont.load_default(size=max(24, H // 18))
    except TypeError:                      # Pillow before 10.1 has one fixed bitmap size
        font = ImageFont.load_default()
    for letter, r in zip(LETTERS, regions):
        x0, y0 = int(r["x"] * W), int(r["y"] * H)
        x1, y1 = int((r["x"] + r["w"]) * W), int((r["y"] + r["h"]) * H)
        draw.rectangle((x0, y0, x1, y1), outline=(0, 0, 0), width=line * 2)
        draw.rectangle((x0 + line // 2, y0 + line // 2, x1 - line // 2, y1 - line // 2),
                       outline=(255, 214, 0), width=line)
        tx, ty = x0 + line * 2, max(0, y0 - font.size - line) if hasattr(font, "size") else y0
        draw.text((tx, ty), letter, fill=(255, 214, 0), font=font,
                  stroke_width=max(2, line // 2), stroke_fill=(0, 0, 0))
    im.save(out, **({"quality": 90} if out.lower().endswith(".jpg") else {}))


def check_lookalikes(scene: str, regions: list[dict], key: str) -> list[str]:
    """Is there a SECOND figure a child could take for herself?

    The identity check cannot see this. It is shown a crop and asked which portrait it holds,
    and a look-alike in a crop honestly answers "portrait 1" — which is how the first busy-town
    picture (2026-09-13) passed with the eldest's target on a stranger in the same braids. The
    busy-town brief now covers every other head, so this asks the opposite question of the
    whole picture: outside our frames, does anyone share a child's uncovered hair? It holds for
    every premise, not only the crowd: a market or a fair can draw a stranger's child too.

    One vision call to NOMINATE (the whole picture, ~$0.002), code drops the far-back and the
    framed, and each survivor is judged as its own crop (~$0.002 each, usually none to three),
    which is where a vision model is reliable (2026-10-20: the one-call version blamed a
    brunette on the blonde frame). The
    identity and locate prompts are untouched, because their answers on the existing pictures
    were measured against exactly those words. Named
    visitors are excluded: they are drawn on purpose and may look alike by design."""
    if not regions:
        return []
    tmp = os.path.join("/tmp", f"region-{os.getpid()}")
    os.makedirs(tmp, exist_ok=True)
    # JPEG, not PNG: a marked 1920x1080 PNG is several MB of base64 and the vision call timed
    # out on it three times running (2026-10-20); the frames survive JPEG at 90.
    marked = os.path.join(tmp, "marked.jpg")
    mark_regions(scene, regions, marked)
    cast = load_cast()
    name = os.path.basename(scene)
    # One retry on an answer we cannot read: a garbled box is the model, not the picture.
    for attempt in (1, 2):
        raw = ask_images(lookalike_prompt(cast, len(regions)), [marked], key,
                         f"look-alikes {name}", max_tokens=LOOKALIKE_MAX_TOKENS)
        try:
            answer = json.loads(unfence(raw))
        except Exception:
            answer = None
        problems, cands = lookalike_candidates(regions, answer)
        if not problems:
            break
    if problems or not cands:
        return problems
    im = Image.open(scene).convert("RGB")
    W, H = im.size
    # Our own children are painted out first. A crop is padded, and on 2026-10-20 the padding
    # of a dark-haired boy's crop took in the youngest's blond head beside it, so the judge
    # matched the youngest — to himself.
    blank = ImageDraw.Draw(im)
    for r in regions:
        blank.rectangle((int(r["x"] * W), int(r["y"] * H),
                         int((r["x"] + r["w"]) * W), int((r["y"] + r["h"]) * H)), fill=(128, 128, 128))
    crops = []
    for i, c in enumerate(cands):
        pad_w, pad_h = c["w"] * 0.15, c["h"] * 0.05
        path = os.path.join(tmp, f"twin{i}.jpg")
        im.crop((int(max(0, c["x"] - pad_w) * W), int(max(0, c["y"] - pad_h) * H),
                 int(min(1, c["x"] + c["w"] + pad_w) * W), int(min(1, c["y"] + c["h"] + pad_h) * H))
                ).save(path, quality=90)
        crops.append(path)
    twins = []
    for letter, crop in zip(LETTERS, crops):
        raw = ask_images(twin_prompt(cast), [crop, *avatars(cast)], key,
                         f"look-alike crop {letter} {name}", max_tokens=LOOKALIKE_MAX_TOKENS)
        try:
            twins.append({"crop": letter, "portrait": json.loads(unfence(raw))["portrait"]})
        except Exception:
            pass                           # left out, so twin_problems refuses it as unanswered
    return twin_problems(regions, cands, {"twins": twins}, slots(cast))


def main(scene_id: str, image: str, dst: str) -> None:
    key = open_door()
    cast = load_cast()
    n = len(cast["children"])
    slot_of = slots(cast)
    print(f"locating {count_words(n)} children in {image} via {PROVIDER}", file=sys.stderr)
    found = locate(image, key)

    regions = []
    bad_boxes = []
    for entry in found:
        p = entry.get("portrait")
        if entry.get("box_2d") is None or p not in range(1, n + 1):
            continue
        why = sane_box(entry["box_2d"])
        if why:
            bad_boxes.append(f"portrait {p}: unusable box — {why}")
            continue
        x, y, w, h = to_fractions(entry["box_2d"])
        region = {"slot": slot_of[p - 1], "portrait": p, "x": x, "y": y, "w": w, "h": h,
                  "find": (entry.get("why") or "").strip()[:70]}
        head = head_box(entry.get("head_2d"), (x, y, w, h))
        if head is not None:
            region["head"] = head
        regions.append(region)
    regions.sort(key=lambda r: r["portrait"])

    # Height is judged on the child as DRAWN, before any padding — otherwise the expansion
    # below would launder a child who is genuinely too far back into a passing measurement.
    #
    # EACH CHILD AGAINST HER OWN FLOOR since 2026-09-24. One shared floor was actively fighting
    # the find-difficulty bands: the whole point of giving the eldest a 0.9in minimum is that
    # she may be drawn small and hidden, and a single floor set for the YOUNGEST would refuse
    # exactly the picture the feature exists to produce. `db/cast.json` carries the per-child
    # `find.min_in`; `MIN_CHILD_HEIGHT_IN` remains the fallback for a cast that has none, and
    # is still the absolute below which nobody is recognisable at all.
    too_far_back = [
        f"slot {r['slot']}: drawn {r['h'] * PANEL_HEIGHT_IN:.2f}in tall, under this child's "
        f"{floor_in_for(r['portrait']):.2f}in floor — too far back for her to find herself"
        for r in regions
        if r["h"] * PANEL_HEIGHT_IN < floor_in_for(r["portrait"])
    ]
    tighten_to_head(regions)
    grow_to_tap_floor(regions)
    fit_overlaps(regions)
    problems = bad_boxes + too_far_back + check(regions, n)
    # The content pass runs EVEN WHEN GEOMETRY FAILS. They are different classes of problem
    # with different fixes — a gutter violation means re-roll the layout, a bare-chested child
    # means the image is wrong — and short-circuiting hid the second behind the first on
    # 2026-09-03, when a scene was refused for a 1px gap while also containing a child the
    # clothing check would have caught. One run should report everything wrong with a scene.
    print("verifying each box holds the right child, fully clothed", file=sys.stderr)
    problems += verify_identity(image, regions, key)
    print("checking nobody else in the picture could be taken for one of them", file=sys.stderr)
    problems += check_lookalikes(image, regions, key)

    for r in regions:
        print(f"  slot {r['slot']}  {r['w'] * LOGICAL_W:5.0f}x{r['h'] * LOGICAL_H:5.0f} logical px"
              f"  at ({r['x']:.3f}, {r['y']:.3f})"
              f"{'  [tightened to the head]' if r.get('tightened') else ''}"
              f"{'  [trimmed to clear a neighbour]' if r.get('trimmed') or r.get('trimmed_h') else ''}"
              f"  — {r['find']}", file=sys.stderr)

    if problems:
        print("\nNOT PROMOTED. " + str(len(problems)) + " problem(s):", file=sys.stderr)
        for p in problems:
            print("  - " + p, file=sys.stderr)
        raise SystemExit(REFUSED)

    # No dog in the cast sheet, no dog pass: there is nothing in the picture to find, and a
    # "found" box would be the finder obliging the question rather than seeing a dog.
    dog = None
    if cast.get("dog"):
        print("locating the dog", file=sys.stderr)
        dog_box = locate_dog(image, key)
        dog = dog_region(dog_box, regions) if dog_box is not None else None

    manifest = {
        "_comment": (
            "Regions found by tools/scene-regions.py, not authored by hand. Activities and "
            "placement are dynamic from 2026-09-02, so they cannot be measured once and "
            "reused. Every check in that script passed, including the one that matters most: "
            "each box was cropped and matched back against its reference portrait."
        ),
        "id": scene_id,
        "image": f"scenes/{scene_id}.jpg",
        "aspect": round(LOGICAL_W / LOGICAL_H, 4),
        "regions": [{"slot": r["slot"], "find": r["find"],
                     "x": round(r["x"], 4), "y": round(r["y"], 4),
                     "w": round(r["w"], 4), "h": round(r["h"], 4),
                     **({"head": r["head"]} if r.get("head") else {})} for r in regions],
    }
    if dog is not None:
        manifest["dog"] = dog
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"\nwrote {dst}", file=sys.stderr)


def heads_only(scene_id: str, image: str, dst: str) -> None:
    """Patch HEAD crops into a manifest the finder has already written, and touch nothing else.

    Same posture as `dog_only`, for the same reason: the child regions in an approved manifest
    were verified against the reference portraits and this pass has no business re-deciding
    them. It calls `locate` for the head boxes, then keeps its hands off `x/y/w/h` — those have
    been grown to the tap floor and gutter-fitted, and re-deriving them here would silently
    undo both.

    Exit 0 whether or not anything was found. A scene with no head crops is a scene; the rail
    simply keeps the cartoon avatars, which is what it did before this existed.
    """
    key = open_door()
    with open(dst, encoding="utf-8") as fh:
        manifest = json.load(fh)
    if manifest.get("id") != scene_id:
        raise SystemExit(f"{dst} is the manifest for {manifest.get('id')!r}, not {scene_id!r}")
    regions = [dict(r) for r in manifest.get("regions", [])]
    by_slot = {r.get("slot"): r for r in regions}
    cast = load_cast()
    n = len(cast["children"])
    slot_of = slots(cast)
    print(f"locating {count_words(n)} heads in {image} via {PROVIDER}", file=sys.stderr)

    found = 0
    for entry in locate(image, key):
        p = entry.get("portrait")
        if p not in range(1, n + 1):
            continue
        region = by_slot.get(slot_of[p - 1])
        if region is None:
            continue
        # Validated against the region ALREADY IN THE FILE, not against the body box this call
        # just produced — the stored one is the verified truth about where that child is.
        body = (region["x"], region["y"], region["w"], region["h"])
        head = head_box(entry.get("head_2d"), body)
        if head is None:
            region.pop("head", None)
            print(f"  slot {region['slot']}: no usable head box — keeping the cartoon avatar",
                  file=sys.stderr)
            continue
        region["head"] = head
        found += 1
        print(f"  slot {region['slot']}: head {head}", file=sys.stderr)

    manifest["regions"] = regions
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"wrote {dst}  ({found}/{n} heads)", file=sys.stderr)


def dog_only(scene_id: str, image: str, dst: str) -> None:
    """Find only the dog and patch him into a manifest the finder has already written.

    Reads `dst`, keeps every child region exactly as it is (they were verified; this pass may
    not touch them), and writes or removes the top-level `dog`. Exit 0 either way — a scene
    with no findable dog is still a scene.
    """
    key = open_door()
    with open(dst, encoding="utf-8") as fh:
        manifest = json.load(fh)
    if manifest.get("id") != scene_id:
        raise SystemExit(f"{dst} is the manifest for {manifest.get('id')!r}, not {scene_id!r}")
    regions = [dict(r) for r in manifest.get("regions", [])]
    if not load_cast().get("dog"):
        print(f"{dst} unchanged (the cast sheet has no dog)", file=sys.stderr)
        return
    print(f"locating the dog in {image} via {PROVIDER}", file=sys.stderr)
    dog_box = locate_dog(image, key)
    dog = dog_region(dog_box, regions) if dog_box is not None else None
    if dog is None and "dog" not in manifest:
        print(f"{dst} unchanged (no dog)", file=sys.stderr)
        return
    if dog is None:
        manifest.pop("dog", None)
    else:
        manifest["dog"] = dog
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"wrote {dst} ({'dog added' if dog else 'no dog'})", file=sys.stderr)


def selftest() -> None:
    """The gutter fitter on measured geometry. No image, no key, no network."""
    def box(slot, x0, y0, x1, y1):
        return {"slot": slot, "x": x0 / LOGICAL_W, "y": y0 / LOGICAL_H,
                "w": (x1 - x0) / LOGICAL_W, "h": (y1 - y0) / LOGICAL_H}

    # 2026w43-autumn-forest-nb2, as the finder measured it: a small girl at the leaf hut stands
    # 8px above the boy's box below her. Refused for the old 12px gutter; clear targets that
    # nearly touch are fine now and nothing is trimmed.
    nb2 = [box(1, 140, 300, 260, 480), box(2, 552, 237, 600, 316), box(0, 470, 324, 794, 486)]
    fit_overlaps(nb2)
    assert check(nb2) == [], check(nb2)
    assert not any(r.get("trimmed") or r.get("trimmed_h") for r in nb2), "a near miss is untouched"

    # 2026w44-halloween-party-lantern-night-eye-level-nb2, as measured: the eldest's target and
    # the middle child's overlap by 28px, 19.6% of the narrower. Split down the middle: each
    # gives 14px and they touch at x=446.
    party = [box(1, 302, 191, 460, 435), box(2, 432, 258, 575, 416), box(0, 587, 319, 746, 540)]
    assert check([dict(r) for r in party]) != [], "the party pair overlaps before fitting"
    fit_overlaps(party)
    assert check(party) == [], check(party)
    eldest, middle = party[0], party[1]
    assert abs((eldest["x"] + eldest["w"]) * LOGICAL_W - 446) < 0.01, eldest
    assert abs(middle["x"] * LOGICAL_W - 446) < 0.01, middle
    assert eldest.get("trimmed") and middle.get("trimmed") and not eldest.get("trimmed_h")

    # Stacked: a 20px overlap across the whole width is split on the horizontal.
    stack = [box(0, 300, 100, 400, 260), box(1, 300, 240, 400, 400), box(2, 700, 100, 800, 400)]
    fit_overlaps(stack)
    assert check(stack) == [], check(stack)
    assert abs((stack[0]["y"] + stack[0]["h"]) * LOGICAL_H - 250) < 0.01
    assert abs(stack[1]["y"] * LOGICAL_H - 250) < 0.01 and stack[1].get("trimmed_h")

    # Over 25%: one child drawn across another is still a refusal, and nothing is shaved.
    over = [box(0, 100, 100, 260, 400), box(1, 200, 200, 300, 450), box(2, 600, 100, 700, 400)]
    before = [dict(r) for r in over]
    fit_overlaps(over)
    assert over == before, "a refused overlap is left as found"
    assert any("more than the 25%" in p for p in check(over)), check(over)
    just_over = [box(0, 100, 100, 200, 400), box(1, 174, 100, 274, 400), box(2, 600, 100, 700, 400)]
    fit_overlaps(just_over)
    assert check(just_over) != [], "26% is refused"
    # 21%: refused under the old 20% (the 2026-10-28 party pair was 20.3%), now split.
    party_pair = [box(0, 100, 100, 200, 400), box(1, 179, 100, 279, 400), box(2, 600, 100, 700, 400)]
    fit_overlaps(party_pair)
    assert check(party_pair) == [], check(party_pair)

    # A target already trimmed to the dime floor (by another neighbour) gives nothing; this
    # neighbour pays the whole 7px overlap.
    floor = [box(0, 300, 100, 300 + ABS_TAP_FLOOR_PX, 400), box(1, 329, 100, 460, 400),
             box(2, 700, 100, 800, 400)]
    floor[0]["trimmed"] = True
    fit_overlaps(floor)
    assert check(floor) == [], check(floor)
    assert abs(floor[0]["w"] * LOGICAL_W - ABS_TAP_FLOOR_PX) < 0.01
    assert abs(floor[1]["x"] * LOGICAL_W - (300 + ABS_TAP_FLOOR_PX)) < 0.01
    # The boy in nb2 as the locator boxed him, squirrel and log included, and his head box.
    boy = box(0, 470, 324, 794, 486)
    boy["head"] = {"x": 681 / LOGICAL_W, "y": 324 / LOGICAL_H, "w": 87 / LOGICAL_W, "h": 78 / LOGICAL_H}
    girl = box(1, 220, 215, 352, 485)
    girl["head"] = {"x": 225 / LOGICAL_W, "y": 216 / LOGICAL_H, "w": 121 / LOGICAL_W, "h": 92 / LOGICAL_H}
    bare = box(2, 552, 237, 600, 316)
    tight = [girl, bare, boy]
    tighten_to_head(tight)
    x0, x1 = boy["x"] * LOGICAL_W, (boy["x"] + boy["w"]) * LOGICAL_W
    assert abs(x0 - 637.5) < 0.01 and abs(x1 - 794) < 0.01, (x0, x1)   # on him, not the squirrel
    assert abs(boy["h"] * LOGICAL_H - 162) < 0.01, "height is never touched"
    assert not girl.get("tightened"), "a box already within two heads is left alone"
    assert abs(bare["w"] * LOGICAL_W - 48) < 0.01, "no head box, no change"
    # The dog in nb2 on the bench beside the boy: 17px over his target. He gives way, and the
    # boy's target does not move. Close is fine; only a dog that cannot clear is dropped.
    import contextlib, io
    def fk(x0, y0, x1, y1):            # logical px -> the locator's [ymin, xmin, ymax, xmax] /1000
        return [y0 / LOGICAL_H * 1000, x0 / LOGICAL_W * 1000, y1 / LOGICAL_H * 1000, x1 / LOGICAL_W * 1000]
    kids = [box(0, 637.5, 324, 794, 486)]
    with contextlib.redirect_stderr(io.StringIO()):
        dog = dog_region(fk(777.6, 324, 859.2, 452.5), kids)
        touching = dog_region(fk(794, 324, 860, 452), kids)
        buried = dog_region(fk(650, 340, 780, 470), kids)
    assert dog is not None, "a dog beside a child is kept"
    assert abs(dog["x"] * LOGICAL_W - 794) < 0.5 and dog["w"] * LOGICAL_W >= ABS_TAP_FLOOR_PX
    assert abs(kids[0]["x"] * LOGICAL_W - 637.5) < 0.01, "the child's target never moves for him"
    assert touching is not None and abs(touching["x"] * LOGICAL_W - 794) < 0.5, "touching is clear"
    assert buried is None, "a dog inside a child's target is dropped"
    # The look-alike verdict: the picture nominates, code drops far-back and framed figures,
    # and the crop answer decides who she resembles.
    three = [box(1, 100, 100, 200, 400), box(2, 400, 150, 480, 400), box(0, 700, 300, 760, 400)]
    slot_of = [1, 2, 0]                                  # portrait p -> slot, as slots() gives it
    def la(x0, y0, x1, y1, where=""):                    # logical px -> the model's 0-1000 box
        return {"where": where, "box_2d": [y0 / LOGICAL_H * 1000, x0 / LOGICAL_W * 1000,
                                                         y1 / LOGICAL_H * 1000, x1 / LOGICAL_W * 1000]}
    assert lookalike_candidates(three, {"children": []}) == ([], [])
    nominees = {"children": [la(300, 150, 360, 380, "by the fountain"),   # 230 tall: a twin of A?
                             la(850, 100, 870, 140),                      # 40 tall: far back
                             la(410, 160, 470, 390),                      # inside B's frame
                             la(305, 155, 355, 375)]}                     # the fountain one again
    probs, cands = lookalike_candidates(three, nominees)
    assert probs == [] and len(cands) == 1 and cands[0]["where"] == "by the fountain", cands
    twin = {"twins": [{"crop": "A", "portrait": 1}]}
    got = twin_problems(three, cands, twin, slot_of)
    assert len(got) == 1 and got[0].startswith("slot 1: a look-alike 77%") and "fountain" in got[0], got
    assert twin_problems(three, cands, {"twins": [{"crop": "A", "portrait": None}]}, slot_of) == []
    # Tall enough to be nominated against the smallest child (100px), too short for the eldest.
    _, mid = lookalike_candidates(three, {"children": [la(300, 250, 330, 380)]})
    assert len(mid) == 1
    assert twin_problems(three, mid, {"twins": [{"crop": "a", "portrait": 1}]}, slot_of) == [], \
        "130px is far back against a 300px eldest"
    assert twin_problems(three, mid, {"twins": [{"crop": "A", "portrait": 3}]}, slot_of) != [], \
        "and a near twin of the 100px youngest"
    edge = {"children": [{"box_2d": [300 / LOGICAL_H * 1000, -5, 500 / LOGICAL_H * 1000, 60]}]}
    probs, at_edge = lookalike_candidates(three, edge)
    assert probs == [] and len(at_edge) == 1 and at_edge[0]["x"] == 0.0, "a child at the edge is clamped"
    # A counted-out ladder is dropped whole; three evenly spaced children are not a ladder,
    # and an uneven row is children standing in a line.
    bench = {"children": [la(300, 250, 330, 380, "real")]
             + [{"where": "rung", "box_2d": [300, 520 + 32 * k, 600, 552 + 32 * k]} for k in range(6)]}
    probs, rung_cands = lookalike_candidates(three, bench)
    assert probs == [] and [c["where"] for c in rung_cands] == ["real"], rung_cands
    assert ladder_rungs([[1, 10, 9, 20], [1, 30, 9, 40], [1, 50, 9, 60]]) == set()
    assert ladder_rungs([[1, 10, 9, 20], [1, 30, 9, 40], [1, 55, 9, 65], [1, 90, 9, 100]]) == set()
    assert ladder_rungs([[1, 10, 9, 20], [1, 30, 9, 40], [1, 50, 9, 60], [1, 70, 9, 80],
                         [2, 70, 9, 80]]) == {0, 1, 2, 3}
    # The swim-pool shape: tapering tiles that settle into an even ladder, all one run.
    taper = [[250, 268, 320, 296], [250, 296, 320, 320], [250, 320, 320, 340],
             [250, 340, 320, 356], [250, 356, 320, 372], [250, 372, 320, 388]]
    assert ladder_rungs(taper + [[250, 600, 320, 640]]) == {0, 1, 2, 3, 4, 5}
    assert ladder_rungs(taper[:3]) == set(), "three tiles are three children"
    for bad in (None, {"children": "none"}, {"children": [{"box_2d": [500, 500, 400, 600]}]},
                {"children": [{"box_2d": [1, 2, 3]}]}, {"children": ["x"]},
                {"children": [{"box_2d": [1, 2, True, 4]}]}):
        assert lookalike_candidates(three, bad)[0] != [], f"{bad!r} must refuse"
    for bad in (None, {"twins": []}, {"twins": [{"crop": "A", "portrait": 4}]},
                {"twins": [{"crop": "A", "portrait": True}]}, {"twins": [{"crop": "A", "portrait": "1"}]}):
        assert twin_problems(three, cands, bad, slot_of) != [], f"{bad!r} must refuse"
    # The marked picture: frames drawn, size unchanged, no network.
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        src, out = os.path.join(d, "s.png"), os.path.join(d, "m.png")
        Image.new("RGB", (1920, 1080), (40, 120, 40)).save(src)
        mark_regions(src, [box(1, 100, 100, 200, 300), box(2, 500, 100, 600, 300)], out)
        m = Image.open(out)
        assert m.size == (1920, 1080) and m.getpixel((200, 400)) != (40, 120, 40), "frame drawn"
        assert m.getpixel((1800, 1000)) == (40, 120, 40), "nothing drawn outside the frames"
    # The claude door: every question that asks for a box is rewritten to pixels, the ones that
    # do not are untouched, and a pixel answer comes back as the 0-1000 box the code above reads.
    cast = load_cast()
    asks_for_boxes = (locate_prompt(cast), DOG_ANSWER, lookalike_prompt(cast, len(cast["children"])))
    for question in asks_for_boxes:
        px = claude_prompt(question, 1344, 756)
        assert "[x1, y1, x2, y2]" in px and "1344 pixels wide and 756 pixels high" in px, px[-400:]
        assert "ymin" not in px and "0-1000" not in px
        assert "judges the CROP" not in px, "only the question that asks mostly_whole is told what it means"
    assert claude_prompt(twin_prompt(cast), 448, 448) == twin_prompt(cast), \
        "a question with no box and no word to define is sent as written"
    asked = verify_prompt(cast, len(cast["children"]))
    told = claude_prompt(asked, 448, 448)
    assert told.startswith(asked) and told.count("mostly_whole judges the CROP") == 1, told[-300:]
    try:
        claude_prompt("boxes as [ymin, xmin, ymax, xmax], normalised to 0-1000 please", 1344, 756)
        raise AssertionError("a wording the rewrite does not know must not be sent")
    except SystemExit:
        pass
    back = json.loads(claude_answer(
        'Here they are:\n```json\n{"children": [{"portrait": 1, "box_2d": [672, 378, 1344, 756], '
        '"head_2d": [700, 380, 760, 440], "why": "x"}, {"portrait": 2, "box_2d": null}]}\n```',
        1344, 756))
    assert back["children"][0]["box_2d"] == [500, 500, 1000, 1000], back
    assert back["children"][0]["head_2d"] == [503, 521, 582, 565], back
    assert back["children"][1]["box_2d"] is None and back["children"][0]["why"] == "x"
    assert sane_box(back["children"][0]["box_2d"]) is None
    edge = json.loads(claude_answer('{"dog": {"box_2d": [-3, 700, 60, 759]}}', 1344, 756))
    assert edge["dog"]["box_2d"] == [926, 0, 1000, 45], "a few pixels past the edge is rounding"
    wrong_space = json.loads(claude_answer('{"dog": {"box_2d": [1500, 800, 1900, 1070]}}', 1344, 756))
    assert sane_box(wrong_space["dog"]["box_2d"]), "a box from some other image size is refused"
    assert claude_answer("I cannot tell.", 1344, 756) == "I cannot tell.", "not JSON: as it came"
    second = json.loads(claude_answer(
        '{"dog": {"box_2d": [precisely 0, 0, 0, 0]}}\n\nCorrection — final answer:\n\n'
        '{"dog": {"box_2d": [672, 378, 1344, 756]}}', 1344, 756))
    assert second == {"dog": {"box_2d": [500, 500, 1000, 1000]}}, "a withdrawn draft is not the answer"
    assert json.loads(claude_answer('{"matches": [{"crop": "A", "portrait": 2}]}', 448, 448)) == {
        "matches": [{"crop": "A", "portrait": 2}]}
    print("claude door OK (three questions rewritten to pixels, answers converted back)")
    print("overlap fitting OK (near miss, split, stacked, over 25%, floor, head-anchored width)")
    print("look-alike verdict OK (a near twin refuses; far back and framed pass; unreadable refuses)")
    print("dog placement OK (beside a child kept, touching kept, inside dropped)")


if __name__ == "__main__":
    argv = sys.argv[1:]
    if argv == ["--selftest"]:
        selftest()
        raise SystemExit(0)
    entry = main
    while argv and argv[0].startswith("--"):
        flag = argv.pop(0)
        if flag == "--dog-only":
            entry = dog_only
        elif flag == "--heads-only":
            entry = heads_only
        elif flag == "--swimwear":
            SWIMWEAR = True
        elif flag == "--flat-scale":
            FLAT_SCALE = True
        elif flag == "--guests-file":
            GUESTS = scene_guests.load_selected(argv.pop(0))
        elif flag == "--dog-doing":
            DOG_DOING = " ".join(argv.pop(0).split())
        elif flag == "--provider":
            PROVIDER = argv.pop(0)
            if PROVIDER not in ("fal", "nous", "claude"):
                raise SystemExit(f"unknown provider {PROVIDER!r}; known: fal, nous, claude")
        else:
            raise SystemExit(f"unknown flag {flag}\n{__doc__}")
    if len(argv) != 3:
        raise SystemExit(__doc__)
    entry(*argv)
