"""Claude through the `claude` CLI, in one place: the finder's door that costs no dollars.

An underscore name for the reason fal_api.py has one: scene-regions.py and scene-week.py both
import it, and the hyphenated scripts cannot be imported themselves.

WHY A CLI AND NOT THE API. The finder's vision calls were the largest line on fal's bill
(2026-11-13: $0.01 a request on an endpoint fal has marked deprecated, about seven requests a
picture), and the household already pays for a Claude plan whose login lives on this machine.
The `claude` command answers a question about attached images under that login with no API key
at all. So this module never reads a key and never names a vault: it runs the CLI, and the CLI
is logged in or it is not.

AN API KEY IN THE ENVIRONMENT IS REMOVED ON PURPOSE. With `ANTHROPIC_API_KEY` set the CLI
would bill that key per token instead of using the plan, silently, and the point of this door
is that it is not metered in dollars. `CLAUDE_CODE_OAUTH_TOKEN` (what `claude setup-token`
mints, for a timer that should not depend on a login stored in a home directory) is kept.

WHAT IT RUNS, and why each flag is there (measured 2026-11-13, CLI 2.1.316):

    claude -p --model <m> --input-format stream-json --output-format stream-json --verbose
           --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands
           --no-session-persistence --system-prompt "<one line>"

`stream-json` input is the only way to attach an image without giving the model a file tool;
`--tools ""` and `--strict-mcp-config` leave it nothing to call; `--setting-sources ""` keeps
this machine's hooks and instruction files out of the question, which is also why the working
directory is an empty one; `--no-session-persistence` leaves no transcript of a child's
picture in the home directory. NOT `--bare`: bare mode never reads the plan login.

COORDINATES ARE THE CALLER'S BUSINESS. Claude answers in absolute pixels of the image as it
was sent, `[x1, y1, x2, y2]` from the top-left, and does badly with normalised numbers, so the
picture is resized HERE, before upload, and `prepare` hands back the size that was sent.
scene-regions.py rewrites its own questions to that convention and converts the answers back.

A FAILURE HERE IS AN ERROR, NEVER A VERDICT. A missing binary, an expired login, a plan limit
and a timeout all end in `SystemExit` with a message, which is exit status 1 from the finder
and "errored, not judged" to scene-week. Nothing in this module may exit 3: that is the
finder's REFUSAL of a picture, and a picture nobody looked at has not been refused.
"""
import base64
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple

from PIL import Image

# Chosen by measurement, not by price: see the table in docs/scenes.md §4. On 50 pictures
# Haiku's boxes lost heads and Sonnet's were loose enough to overlap; Opus drew the tightest
# and agreed with the wall's own record most often. An alias, so the CLI resolves it to the
# current model of that tier, and a new tier is a new measurement.
MODEL = os.environ.get("SCENE_CLAUDE_MODEL", "opus")

# One visual token is a 28x28 patch. 1344x756 is a 16:9 picture on whole patches (48x27), and
# it is the size every measurement was taken at.
PICTURE_LONG_EDGE = 1344
# A committed portrait rides along as a reference; it is not searched.
PORTRAIT_LONG_EDGE = 392
PORTRAIT_DIR = "assets/avatars/"
# A crop of one child can be forty pixels wide, which is two patches. Enlarging adds no detail
# but gives the model enough tokens to look at what is there.
CROP_MIN_LONG_EDGE = 448

SYSTEM_PROMPT = ("You answer questions about children's storybook illustrations. "
                 "You answer with JSON only, exactly in the shape asked for.")

# Kept from the caller's environment although it starts with CLAUDE: how a timer authenticates
# (see the module docstring) and where a non-default install keeps its login.
KEPT_ENV = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR")
DROPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
SECRET_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET")


class Sent(NamedTuple):
    """One image as it will be uploaded, and the pixel size the model will see."""
    data: str
    width: int
    height: int


def binary() -> str:
    """The `claude` executable. `SCENE_CLAUDE_BIN` wins; then PATH; then where the installer
    puts it, because a systemd unit's PATH does not include a home directory."""
    named = os.environ.get("SCENE_CLAUDE_BIN")
    places = [named] if named else [shutil.which("claude"),
                                    str(pathlib.Path.home() / ".local/bin/claude")]
    for place in places:
        if place and (shutil.which(place) or pathlib.Path(place).is_file()):
            return place
    raise SystemExit("the claude CLI was not found (on PATH, in ~/.local/bin, or at "
                     "SCENE_CLAUDE_BIN); install it or use --provider fal")


def child_env(max_tokens: int | None = None) -> dict:
    """The environment the CLI runs in: this session's own CLAUDE* variables removed (a CLI
    started from inside another one must not think it is that one), any API key removed, and
    the two variables in KEPT_ENV passed through. The timer runs this under `op run`, so the
    environment also holds other services' keys; none of them is the CLI's business."""
    env = {k: v for k, v in os.environ.items()
           if k in KEPT_ENV or not (k.startswith("CLAUDE") or k in DROPPED_ENV
                                    or k.endswith(SECRET_SUFFIXES))}
    if max_tokens:
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(max_tokens)
    return env


def target_size(width: int, height: int, portrait: bool) -> tuple[int, int]:
    """The size an image is sent at. Portraits and pictures are only ever made smaller; a small
    crop is enlarged to CROP_MIN_LONG_EDGE. The aspect ratio is kept to the nearest pixel."""
    long_edge = max(width, height)
    cap = PORTRAIT_LONG_EDGE if portrait else PICTURE_LONG_EDGE
    if long_edge > cap:
        want = cap
    elif not portrait and long_edge < CROP_MIN_LONG_EDGE:
        want = CROP_MIN_LONG_EDGE
    else:
        return width, height
    scale = want / long_edge
    return max(1, round(width * scale)), max(1, round(height * scale))


def prepare(paths: list[str]) -> list[Sent]:
    """Each image as a base64 JPEG at the size the model will see it. The first one's size is
    what a pixel answer is measured in."""
    out = []
    for path in paths:
        im = Image.open(path).convert("RGB")
        size = target_size(*im.size, portrait=PORTRAIT_DIR in str(path).replace(os.sep, "/"))
        if size != im.size:
            im = im.resize(size, Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
        out.append(Sent(base64.b64encode(buf.getvalue()).decode(), *im.size))
    return out


_CWD: str | None = None


def _empty_dir() -> str:
    """A working directory with nothing in it, so no project file can join the question."""
    global _CWD
    if _CWD is None or not os.path.isdir(_CWD):
        _CWD = tempfile.mkdtemp(prefix="claude-vision-")
    return _CWD


def _once(message: str, model: str, timeout: int, max_tokens: int | None) -> dict:
    """One CLI run. Returns the final `result` event, or raises RuntimeError saying why there
    was not a usable one."""
    try:
        run = subprocess.run(
            [binary(), "-p", "--model", model,
             "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
             "--tools", "", "--strict-mcp-config", "--setting-sources", "",
             "--disable-slash-commands", "--no-session-persistence",
             "--system-prompt", SYSTEM_PROMPT],
            input=message + "\n", capture_output=True, text=True, timeout=timeout,
            env=child_env(max_tokens), cwd=_empty_dir(),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"no answer in {timeout}s")
    result = None
    for line in run.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            result = event
    if result is None:
        tail = (run.stderr or run.stdout).strip()[-300:]
        raise RuntimeError(f"exit {run.returncode} and no result: {tail or 'no output'}")
    if result.get("is_error") or not isinstance(result.get("result"), str):
        said = str(result.get("result") or result.get("subtype") or "")[:300]
        raise RuntimeError(f"the CLI reported an error: {said or 'no message'}")
    return result


def ask(prompt: str, images: list[Sent], purpose: str, max_tokens: int | None = None,
        model: str | None = None, timeout: int = 300, attempts: int = 3) -> str:
    """One text answer about zero or more prepared images. Every failure is retried, because
    from here a dropped connection, a busy plan and a slow model look the same, and after
    `attempts` it is a SystemExit carrying the CLI's own words."""
    model = model or MODEL
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": im.data}} for im in images]
    content.append({"type": "text", "text": prompt})
    message = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
    last = ""
    for attempt in range(attempts):
        started = time.monotonic()
        try:
            result = _once(message, model, timeout, max_tokens)
        except RuntimeError as err:
            last = str(err)
        else:
            usage = result.get("usage") or {}
            read = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                   "cache_read_input_tokens"))
            print(f"  claude {model}: {time.monotonic() - started:.1f}s, {read} tokens in, "
                  f"{usage.get('output_tokens', '?')} out  ({purpose})", file=sys.stderr)
            return result["result"]
        if attempt + 1 < attempts:
            wait = 4 * (attempt + 1)
            print(f"  claude call failed ({last}); retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise SystemExit(f"the claude CLI failed {attempts} times: {last}")


def check(live: bool = False) -> None:
    """Fail before the first real call, not inside it. `live` also asks a two-word question,
    which is the only way to learn that the login has expired or the plan is used up — worth
    it before a picture is PAID for, since the finder runs after the draw."""
    binary()
    if live:
        ask('Answer with exactly this JSON and nothing else: {"ok": true}', [], "preflight",
            attempts=2, timeout=120)


def selftest() -> None:
    assert target_size(1920, 1080, False) == (1344, 756), "a 16:9 picture lands on whole patches"
    assert target_size(1344, 756, False) == (1344, 756), "an image at the cap is left alone"
    assert target_size(1024, 1024, True) == (392, 392), "a portrait is a small reference"
    assert target_size(300, 300, True) == (300, 300), "and is never enlarged"
    assert target_size(40, 110, False) == (163, 448), "a small crop is enlarged, in proportion"
    assert target_size(600, 500, False) == (600, 500), "a crop that is big enough is untouched"

    saved = dict(os.environ)
    try:
        os.environ.update({"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s", "ANTHROPIC_API_KEY": "k",
                           "CLAUDE_CODE_OAUTH_TOKEN": "t", "CLAUDE_CONFIG_DIR": "/x"})
        env = child_env()
        assert "CLAUDECODE" not in env and "CLAUDE_CODE_SESSION_ID" not in env, "a nested session leaks"
        assert "ANTHROPIC_API_KEY" not in env, "an API key would bill per token instead of the plan"
        os.environ.update({"FAL_KEY": "f", "OP_SERVICE_ACCOUNT_TOKEN": "o"})
        env = child_env()
        assert "FAL_KEY" not in env and "OP_SERVICE_ACCOUNT_TOKEN" not in env, "another service's key leaks"
        assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "t" and env["CLAUDE_CONFIG_DIR"] == "/x"
        assert "CLAUDE_CODE_MAX_OUTPUT_TOKENS" not in env
        assert child_env(8000)["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "8000"
    finally:
        os.environ.clear()
        os.environ.update(saved)

    with tempfile.TemporaryDirectory() as tmp:
        big = os.path.join(tmp, "scene.png")
        Image.new("RGBA", (1920, 1080), (10, 20, 30, 255)).save(big)
        os.makedirs(os.path.join(tmp, "assets", "avatars"))
        face = os.path.join(tmp, "assets", "avatars", "a.jpg")
        Image.new("RGB", (1024, 1024), (200, 180, 160)).save(face)
        sent = prepare([big, face])
        assert (sent[0].width, sent[0].height) == (1344, 756)
        assert (sent[1].width, sent[1].height) == (392, 392)
        assert Image.open(io.BytesIO(base64.b64decode(sent[0].data))).size == (1344, 756)
    print("claude door OK — sizes, environment and upload shape (no call made)")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    elif sys.argv[1:] == ["--check"]:
        check(live=True)
        print(f"claude door OK — the CLI answered as {MODEL}")
    else:
        raise SystemExit("usage: claude_vision.py --selftest | --check")
