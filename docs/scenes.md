# Pictures (scenes)

This page is the newcomer's guide to the wall's pictures: what a scene is, how one is made,
what it costs, and which rules keep the children recognisable and the household's data at
home. Each number below names the file it comes from. For the design history, see
[scene-pipeline.md](scene-pipeline.md), [scene-imagery-plan.md](scene-imagery-plan.md) and
[scene-prompting-review.md](scene-prompting-review.md).

## 1. What a scene is

![The idle wall](images/wall-picture.png)

A scene is a picture of the household's children, with the dog hidden somewhere in it, plus a
manifest. The manifest holds one tap target per child, a head box for each, and an optional
box for the dog. The picture is the wall's home screen and also its navigation: a child finds
herself in the picture and taps herself to open her own screen. A pre-reader can do that
without reading a word.

![A child's screen, opened from the picture](images/child-picture.png)

Tap the dog and his sheet opens: the pet chores he is asking for, and the things he did this
week.

![The dog's sheet](images/dog-sheet.png)

Each picture is shaped by your week. Two runs a week (Sunday and Wednesday nights) each
offer two candidates. A text model, the *director*, reads the coming days: the forecast, the
holiday, the calendar and any visiting family. It then chooses the setting, style and camera.
A birthday party on the calendar can become a party picture, and a book fair a library, with
nobody asking. On a quiet week it picks something fresh from the season's settings. Visiting
cousins listed in `db/guests.json` join the picture, described rather than named. By default
the director sees only event *categories*. Set `scenes.shareTitles` to `true` to let it read
titles too. An all-day event whose title starts with `scene:` still asks for something
outright, such as `scene: ski trip`.
[scene-pipeline.md](scene-pipeline.md) §2 has the design.

`scenes.mode` in `household.json` picks one of three modes ([household-config.md](household-config.md)):

- **`off`**: no picture. The wall opens on the board.
- **`static`**: your own picture, free (§6). The timer does nothing.
- **`generated`** (the default): two new candidate pictures each week (§5).

## 2. The identity rule

A generated picture is useful only if each child can find herself in it. "The same child" is
defined narrowly, as three things: **how many children there are, their height order, and
their hair**. Clothes and faces are allowed to change from week to week, and the prompt says
so. This definition comes from the 2026-09-12 measurements in
[scene-imagery-plan.md](scene-imagery-plan.md) §1. A model that drew a child in a different
jacket had held the cast. A model that drew four children had not.

Identity reaches the model through two channels:

- **Text.** The cast file (`db/cast.json`, gitignored; the synthetic twin is
  `db/cast.example.json`) describes each child's hair and relative height.
  `tools/scene_cast.py` turns it into words.
- **Avatars.** The three committed portraits in `assets/avatars/` are attached to every call.
  When the text and the picture disagree, the model copies the picture. A haircut therefore
  needs a change to the cast file AND to the avatar.

Two more rules:

- **Describe, never name.** A setting from a book is written as what is in it, never as a title,
  character or place name. Named characters are refused far more often than described ones:
  the study cited in [scene-ideas.md](scene-ideas.md) found 91.7 % refusals on GPT Image 2 and
  41.7 % on Nano Banana 2.
- **Child A, Child B, Child C.** Committed files and examples use only the synthetic cast.
  Real names, ages and photographs stay in gitignored files and never enter a prompt as
  committed text.

## 3. Styles

Styles are listed in `tools/scene-styles.json`, in three families:

- **illustration**: house, pencil-spot, dreamlike, cozy-painted, naive-crayon, lantern-night.
- **anime**: anime.
- **render**: soft-3d, claymation, paper-diorama, low-poly.

The `render` family is **a render, never a photo**. A stylised 3D frame is a drawing made with
a different tool, and every render style specifies cartoon proportions, bead eyes, cut paper or
flat facets. A photorealistic style was tried and removed on 2026-09-18. The faces it drew were
almost, but not quite, the children's, which looked worse than a drawing.
`check_tables()` in `tools/scene-week.py` refuses to run, before any spending, if a style or
premise brings the `photoreal` family back.

`scenes.styles` in `household.json` limits the rotation to the styles you list. The rotation
skips any style used by the three most recent pictures.

## 4. Models

Every paid image call goes through `tools/fal_api.py`. Its `MODELS` allowlist is a guardrail:
a model that draws four children produces a picture that looks like a scene and is not one.

| Model | List price / image | Families | Measured |
|---|---|---|---|
| `openai/gpt-image-2.5/flare/edit` | about $0.065 | illustration, anime, render | **the default since 2026-11-13.** Two briefs, both held the cast; not through the cast probe; never drawn an anime or render style |
| `openai/gpt-image-2/edit` | $0.053 | illustration, anime, render | holds the cast; best height order; cheapest that works; 1920×1072 |
| `fal-ai/nano-banana-2/edit` | $0.12 | illustration, anime, render | holds the cast; once put the eldest at the back |
| `fal-ai/nano-banana-pro/edit` | $0.15 | illustration, anime, render | holds everything |
| `fal-ai/flux-2-pro/edit` | $0.05 | illustration only | holds the cast in cartoon; cannot leave the avatars' style |

Prices and families: `tools/fal_api.py` (`MODELS`, list prices as of 2026-09-12; the GPT Image
2.5 price is fal's table for a high-quality 1920×1080 edit plus two more portraits, an estimate).
Verdicts for the four older models: [scene-imagery-plan.md](scene-imagery-plan.md) §1.

**GPT Image 2.5 draws every family by default** (`DEFAULT_FOR_FAMILY` in `tools/fal_api.py`),
so both pictures of a run come from it and their ids end `-gpt25`. It was on trial for one run,
`2026-W46b`: the run's two briefs were each drawn by it and by the model it replaced, all four
passed the finder, and the household chose it. That is two pictures, both in an illustration
style. Until then `illustration` used gpt-image-2 and `anime` and `render` used nano-banana-2,
and a run's two pictures were forced onto two different models.

To go back, for everything or for one family, edit `DEFAULT_FOR_FAMILY`; for one style, give
its row in `tools/scene-styles.json` a `model`. Both change the draw digest, so cached pictures
are drawn again, and `test/fixtures/prompt-v2.example.digest` must be regenerated on purpose.
A forced `--setting`, which offers one brief twice, takes the default and the next allowed
model (gpt-image-2).

**A model on trial** carries `"trial": True` in `MODELS`. The timer never chooses it
(`allowed_for` leaves it out); it draws only when a person names it:

```bash
bash tools/scene-week-timer.sh --week 2026-W46b --model fal-ai/nano-banana-pro/edit
```

`--model` draws every brief of the run on that one model and puts the model's short name in
the candidate id (`…-nbpro`), so a named run sits beside the run's own pictures and both draw
the same frozen brief. It takes any model in `MODELS`, on trial or not. A trial model has not
been through the cast probe: the finder and the approver are what stand between its picture
and the wall. Nothing is on trial now.

These models were measured and are **not** on the allowlist:

| Model | Why not | Source |
|---|---|---|
| `fal-ai/bytedance/seedream/v4/edit` | drew four children | scene-imagery-plan.md §1 |
| `fal-ai/flux-pro/kontext/max/multi` | drew the wrong children, or two | scene-imagery-plan.md §1 |
| `fal-ai/nano-banana/edit` | held identity but could not leave the avatars' style | scene-imagery-plan.md §1 |
| `fal-ai/gpt-image-1.5/edit` | held identity, 3:2 only; superseded by gpt-image-2 | scene-imagery-plan.md §1 |
| NVIDIA `flux.1-dev` (free) | text-to-image, so it cannot take the avatars. In five scenes it drew four children, two children, three blondes, and three children seen from behind | CLAUDE.md, "Free image generation is not an option" |

Any text-to-image service has the same flaw as the last row: it cannot take the avatars, so it
cannot hold the cast. Three 256-pixel avatars were enough. No model training is needed
([scene-imagery-plan.md](scene-imagery-plan.md) §2).

The **finder** (`tools/scene-regions.py`) is a vision model, and `scenes.finder` chooses which
door it uses. `null` follows the image provider, which on fal means `google/gemini-2.5-flash`
through `fal-ai/any-llm/vision`. `"claude"` runs the `claude` command line under the login
already on the host (`tools/claude_vision.py`), which costs plan usage and no dollars. The
**activity writer** is a text model at about $0.002 a call (`tools/fal_api.py`, `VISION_*` and
`TEXT_MODELS`).

**Why a second door.** Checked on fal's model pages on 2026-11-13, `fal-ai/any-llm/vision`
bills $0.01 a request and is marked deprecated, and the finder makes about seven requests a
picture. That is more than a gpt-image-2 picture costs to draw.

**Which Claude model, measured 2026-11-13.** Each model ran the whole finder on 50 pictures
from the wall's history: 32 that the fal finder had accepted and 18 it had not. Agreement with
that record is a comparison, not a score, because the record has its own mistakes.

| Model | Agrees on the 32 accepted | Accepts of the other 18 | Same child in the box | Median box overlap | Dog found, of 29 | Seconds a picture |
|---|---|---|---|---|---|---|
| Haiku | 18 | 9 | 96 of 96 | 0.76 | 16 | 23 |
| Sonnet | 25 | 11 | 96 of 96 | 0.79 | 23 | 16 |
| **Opus** | **27** | 9 | 96 of 96 | **0.82** | **25** | 19 |

Haiku's row is from the first run, before the wording change below; Sonnet's and Opus's are
from the second. No model ever boxed the wrong child. They differ in how well the box fits:

- **Haiku** lost heads. Four of its boxes held a body with no head, and it refused faces that
  are plainly visible.
- **Sonnet** drew loose boxes that took in a raised arm or a prop, so three accepted pictures
  were refused for targets overlapping by more than 25%. It also once answered with a draft,
  the word "Correction" and a second answer; `loose_json` reads the last object for that reason.
- **Opus** drew the tightest boxes and is the default (`MODEL` in `tools/claude_vision.py`;
  `SCENE_CLAUDE_MODEL` overrides it).

Three things to know when a verdict looks odd:

- **Claude reads "mostly whole" of the drawing, and Gemini reads it of the crop.** In the
  first run Opus refused five accepted pictures for a child drawn waist-up behind a table or
  a book. `CLAUDE_MEANS` in `tools/scene-regions.py` now tells the Claude door what the word
  is for, and three of the five came back. The fal question is unchanged.
- **Claude is stricter about look-alikes.** Three of Opus's five disagreements are a
  background child between half and four fifths of one of the cast's height. The threshold is
  the same (`LOOKALIKE_MIN_HEIGHT`); Claude nominates more figures.
- **A borderline picture can change verdict between runs.** Four of Opus's 50 verdicts changed
  between the two runs for reasons other than the wording: a look-alike near half height, a
  child at the height floor, a box edge. A refusal still costs nothing but that candidate.

The nine pictures Opus accepted that fal had not were each looked at with the boxes drawn on
them. Two were refused under the gutter rule removed on 2026-10-27, two for the leotard rule
changed on 2026-11-08, one by a fal call that returned nothing readable, and one was never
judged because the fal call failed. Three are borderline in the ways listed above.

## 5. Costs, the cap and the ledger

| Item | Cost | Source |
|---|---|---|
| One GPT Image 2.5 picture | about $0.065 (estimate) | `tools/fal_api.py` |
| One gpt-image-2 picture | $0.053 | `tools/fal_api.py` |
| One nano-banana-2 picture | $0.12 | `tools/fal_api.py` |
| One nano-banana-pro picture | $0.15 | `tools/fal_api.py` |
| One finder request on fal | $0.01 (fal's model page, 2026-11-13) | the ledger records it at `VISION_PRICE`, $0.003, which is too low |
| One finder request on Claude | $0, plan usage | `tools/claude_vision.py` |
| One activity-writer call | about $0.002 | `tools/fal_api.py` `TEXT_MODELS` |
| A pair with the Claude finder | about $0.14 | 2 × 0.065 + writer and director |
| A pair with the fal finder | about $0.28 | the same, plus about 7 requests a picture |

A pair is two GPT Image 2.5 pictures, two writer calls and one director call. The finder
makes about seven requests a picture on fal (locate, verify, the
dog, and one per look-alike candidate) and four or five on Claude.

**The ledger understates fal vision.** `db/fal-ledger.jsonl` prices a vision request at
`VISION_PRICE`, a placeholder from before fal published a price. Read fal's dashboard for
what the finder cost, not the ledger.

**The cap.** `scenes.weeklyBudgetUsd` in `household.json` caps spending. It defaults to `null`,
which means no cap, and the example household sets `1.0`. `scene-week.py` checks the cap
before drawing anything, against the ledger's spending over the last seven days plus a
deliberately pessimistic projection. The projection counts each picture twice, because a
re-run after a prompt change buys it again (`budget()` in `tools/scene-week.py`). A dry run of
the example household prints:

```
budget  : spent $0.00 of $1.00 this week, this run $0.360 (pictures $0.346, finder $0.012, writer $0.002)
```

With `scenes.finder` set to `"claude"` the finder term is $0.000, because nothing the Claude
door does is billed by fal. With the fal finder the projection uses the ledger's `VISION_PRICE`
and two requests a picture, so it is lower than what fal will bill.

If the run would go over the cap, `scene-week.py` draws nothing and exits with status 3. The
timer does not retry a 3 or a refusal (1), because a retry would only pay again
(`RestartPreventExitStatus=1 3` in `stacks/wall/systemd/scene-week.service`). It does retry an
error (2), every 30 minutes, at most four times. [runbook.md](runbook.md) §6 lists every exit.

**The ledger.** fal has no balance API and puts no cost in its responses. `tools/fal_api.py`
therefore appends every paid call to `db/fal-ledger.jsonl` (gitignored), with the model, the
list price and the purpose. `python3 tools/fal_api.py` prints the total.

## 6. Candidates, approval and the baseline

A generated picture is a **candidate** and is never put up automatically. Each Sunday and
Wednesday at 02:30, `scene-week.timer` offers two different pictures, each its own place, style and model, and at least one of
them a place the director invented. A grown-up
chooses one on the Pictures screen. **Approving is selecting**: the wall shows the most
recently approved picture, so approving an old one again is how you go back. Approving needs no
PIN. Retiring a picture needs the PIN.

![The Pictures catalog](images/pictures-catalog.png)

**The baseline.** One drawn picture is committed in `assets/scenes/`, together with a
figure-free `backdrop`. Both are registered on first boot, so a fresh database always has a
picture. The baseline was drawn for three children. It is approved only on a database whose
household has exactly that many active children; otherwise it waits as a candidate.

**A free picture.** To put up your own photo or drawing without any image service:

```bash
npm run provision -- --add-backdrop porch.jpg --id porch    # JPEG or PNG, 4 MB or less
```

The picture goes up at once. It has no tap targets, so the children use the avatars on the
rail to open their screens.

A household with no children gets the `backdrop` the same way, because the baseline does not
fit it:

![A household with no children: the figure-free backdrop](images/wall-nokids.png)

## 7. Trying it for free

```bash
python3 tools/scene-week.py --dry-run
```

`--dry-run` needs no API key. It prints the week's setting, style, camera, both candidates
and the budget line, then stops with "nothing generated, nothing registered, nothing spent."
Add `--no-context` to skip the week's weather and calendar brief. The style rotation reads the
running wall over `docker exec`. Without Docker, the dry run says so and uses the rotation's
pick.

To generate for real, set `FAL_KEY`. The timer reads it through `op run` from
`tools/op.env`, which you copy from `tools/op.env.example`.

## 8. The three guardrails

These are code, not instructions to a person or a model:

1. **`tools/prompt_guard.py`** refuses any attachment that is not committed house art inside
   `assets/`. That check is what makes it impossible to send a photograph of a child to an
   image model. It also scans the prompt for roster names and family relationships ("my
   daughter"). Under the default `POLICY = "described"` those matches are only reported, as
   advisories on the receipt, and do not stop the call; `POLICY = "redacted"` refuses them. `npm run verify:prompts` runs its self-test.
2. **`npm run verify:spoilers`** (`tools/scene_story.py --selftest`). A book-themed setting
   shows only moments the children have already read: each moment carries the point in the
   books where a reader meets it, and the household records how far it has read. The
   self-test checks the comparison. It cannot check that a moment is tagged correctly.
3. **The clothed check.** The prompt requires every child fully clothed (`CLOTHED_V2` in
   `tools/gen-scene.py`), and the finder asks the vision model whether each child is fully
   clothed, then refuses the picture if one is not (`tools/scene-regions.py`). Swimwear is a
   per-setting opt-in that still means a covered top and covered bottoms.

## 9. Avatars

The three avatars in `assets/avatars/` are 256×256 JPEGs. They are the strongest identity
channel (§2), and they also appear on the wall's rail. The public tree ships synthetic avatars
of invented children.

To change one detail of an avatar, such as a haircut, edit it in place:

```bash
python3 tools/edit-avatar.py assets/avatars/a.jpg "short brown hair" out.jpg --changing hair
```

`--changing` names what the edit may change. Without it, the prompt asks the model to keep
the hair the same, and a hair edit then fails. The default provider is fal, on gpt-image-2
($0.053), and the call is written to the ledger. After an avatar changes, the next picture is
drawn from the new one. Pictures already approved keep the old look.
