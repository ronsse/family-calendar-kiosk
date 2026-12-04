/**
 * The scene tools for a cast of any size, with the household's preferences and budget
 * (2026-10-12). Python under test, driven from node like the settings contract test.
 *
 * What is pinned here, and why it is money: for THREE children the generator's prompt and draw
 * digest are frozen by a fixture. `scene-week` passes `--reuse-if-same`, which reuses a cached
 * picture only when the digest matches, so a byte change in the three-child prompt is a paid
 * redraw of a picture the household already has, every Sunday. Then: a cast of one draws one
 * child and no dog, a cast of none is refused, and the household's `scenes` block (mode,
 * allowlists, budget) is enforced BEFORE anything is spent.
 *
 * NOTHING HERE SPENDS. `gen-scene.py` is only ever run with `--print-prompt` / `--print-digest`,
 * and every `scene-week.py` call goes through `sceneWeek()`, which always adds `--dry-run` and
 * `--no-context` (no forecast fetch) and points the wall reads at a container that does not
 * exist. No API key is in the environment of any child process.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const FIXTURE = 'test/fixtures/prompt-v2.example.txt';
// sha256 draw digest for the fixture's arguments (prompt, provider fal, the illustration
// family's default model (GPT Image 2.5 since 2026-11-13, when it was regenerated), seed 1,
// the three committed avatars). The avatars are hashed by content, so the digest is a property
// of WHICH avatars are committed: it lives in a file, and the public build overlays its own
// (tools/release/public-assets/) alongside the public avatars.
const FIXTURE_DIGEST = readFileSync('test/fixtures/prompt-v2.example.digest', 'utf8').trim();
const EXAMPLE_CAST = 'db/cast.example.json';
const EXAMPLE_HOUSEHOLD = 'db/household.example.json';

interface Setting { id: string; setting: string; crowd: string; season: number[] }
const SETTINGS: Setting[] = JSON.parse(readFileSync('tools/scene-settings.json', 'utf8')).settings;
const FIRST = SETTINGS[0] as Setting; // the fixture was recorded on the first setting

// No secret ever reaches a child process: the keys are stripped even if the shell has them.
function cleanEnv(extra: Record<string, string>): NodeJS.ProcessEnv {
  // FAL_LEDGER: an empty ledger, so the household's real spend never trips the weekly budget.
  // The caller's secrets are stripped BEFORE `extra` is applied, so a test can still pass a
  // fake one on purpose (the timer test does) and have it arrive.
  const env: NodeJS.ProcessEnv = { ...process.env };
  for (const k of ['FAL_KEY', 'NOUS_API_KEY', 'NVIDIA_API_KEY', 'OP_SERVICE_ACCOUNT_TOKEN']) delete env[k];
  return {
    ...env,
    WALL_CONTAINER: 'ge-no-such-container',
    FAL_LEDGER: join(tmpdir(), `unit-g-no-ledger-${process.pid}.jsonl`),
    ...extra,
  };
}

// TABLE MODE, explicitly. The fixture is the activity TABLE's pick: gen-scene draws from the table
// whenever no `--activities-file` is passed, which is what `scenes.activities: "table"` (and a
// written set that fell back) produces. A written set is a different prompt by design, so it
// never touches the fixture; `extra` exists for the tests that pass one.
function genScene(mode: '--print-prompt' | '--print-digest', cast: string, extra: string[] = []) {
  return spawnSync('python3', [
    'tools/gen-scene.py', mode, '--style', 'house', '--composition', 'eye-level',
    '--season', 'summer', '--tags', 'forest', '--seed', '1', '--prompt-version', '2', ...extra,
    FIRST.setting, FIRST.crowd, '/nonexistent/x.jpg',
  ], { encoding: 'utf8', env: cleanEnv({ SCENE_CAST: cast }) });
}

// Written activity sets are read from SCENE_ACTIVITIES_DIR; by default a directory that does not
// exist, so no test ever sees the household's own frozen sets in db/scene-activities/.
const NO_ACTIVITIES = join(tmpdir(), `unit-g-no-activities-${process.pid}`);
const SNOWY_HILL = JSON.parse(readFileSync('tools/scene-settings.json', 'utf8'))
  .settings.find((x: { id: string }) => x.id === 'snowy-hill');
const NO_DIRECTOR = join(tmpdir(), `unit-g-no-director-${process.pid}`);

function sceneWeek(opts: { cast?: string; household: string; args?: string[]; activitiesDir?: string; directorDir?: string }) {
  const args = ['tools/scene-week.py', '--dry-run', '--no-context', ...(opts.args ?? [])];
  assert.ok(args.includes('--dry-run'));
  const r = spawnSync('python3', args, {
    encoding: 'utf8',
    env: cleanEnv({
      SCENE_CAST: opts.cast ?? EXAMPLE_CAST,
      HOUSEHOLD_CONFIG: opts.household,
      SCENE_ACTIVITIES_DIR: opts.activitiesDir ?? NO_ACTIVITIES,
      SCENE_DIRECTOR_DIR: opts.directorDir ?? NO_DIRECTOR,
    }),
  });
  return { status: r.status, out: `${r.stdout}${r.stderr}` };
}

function withTmp(fn: (dir: string) => void) {
  const dir = mkdtempSync(join(tmpdir(), 'unit-g-tools-'));
  try {
    fn(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function household(dir: string, scenes: Record<string, unknown>): string {
  const h = JSON.parse(readFileSync(EXAMPLE_HOUSEHOLD, 'utf8'));
  h.scenes = { ...h.scenes, ...scenes };
  const path = join(dir, 'household.json');
  writeFileSync(path, JSON.stringify(h));
  return path;
}

function castOf(dir: string, children: number, dog: boolean): string {
  const c = JSON.parse(readFileSync(EXAMPLE_CAST, 'utf8'));
  c.children = c.children.slice(0, children);
  if (!dog) delete c.dog;
  const path = join(dir, `cast${children}.json`);
  writeFileSync(path, JSON.stringify(c));
  return path;
}

test('(a) the three-child prompt is byte-identical to the frozen fixture (table mode)', () => {
  const r = genScene('--print-prompt', EXAMPLE_CAST);
  assert.equal(r.status, 0, r.stderr);
  assert.equal(r.stdout, readFileSync(FIXTURE, 'utf8'));
});

test('(b) the three-child draw digest is the recorded one, so cached pictures are reused', () => {
  const r = genScene('--print-digest', EXAMPLE_CAST);
  assert.equal(r.status, 0, r.stderr);
  assert.equal(r.stdout.trim(), FIXTURE_DIGEST);
});

// THE DOG'S MOOD (2026-10-18, tools/scene-dog.json). `hiding` passes no flag, so (a) and (b) above
// ARE its test; a mood changes the dog's sentence and nothing else, and reaches the dry run.
test('a dog mood rewrites only the dog sentence; hiding is the fixture', () => {
  const r = genScene('--print-prompt', EXAMPLE_CAST, ['--dog-doing', 'chasing his own tail in a blur of fur']);
  assert.equal(r.status, 0, r.stderr);
  const want = readFileSync(FIXTURE, 'utf8').split('\n');
  const got = r.stdout.split('\n');
  assert.equal(got.length, want.length);
  const changed = got.filter((line, i) => line !== want[i]);
  assert.equal(changed.length, 1, changed.join('\n'));
  assert.match(changed[0] as string, /He is chasing his own tail in a blur of fur\. .*away from the children/);
  assert.doesNotMatch(changed[0] as string, /[Hh]idden/);
});

test('the week dry run names the dog\'s mood', () => {
  withTmp((dir) => {
    const r = sceneWeek({ household: household(dir, {}), args: ['--no-director'] });
    assert.equal(r.status, 0, r.out);
    assert.match(r.out, /^dog {5}: [a-z-]+/m);
  });
});

test('(c) a cast of one draws one child and no dog, and the week dry-runs', () => {
  withTmp((dir) => {
    const one = castOf(dir, 1, false);
    const r = genScene('--print-prompt', one);
    assert.equal(r.status, 0, r.stderr);
    assert.match(r.stdout, /One particular child is the subject of this picture/);
    assert.match(r.stdout, /The child \(portrait 1\)/);
    // "three-quarter" is a face angle, not a headcount.
    assert.doesNotMatch(r.stdout, /\bthree\b(?!-quarter)/i);
    assert.doesNotMatch(r.stdout, /portrait 2/);
    const dog = JSON.parse(readFileSync(EXAMPLE_CAST, 'utf8')).dog.breed as string;
    assert.ok(!r.stdout.includes(dog.slice(0, 40)), 'a cast with no dog must draw no dog');
    const w = sceneWeek({ cast: one, household: household(dir, { weeklyBudgetUsd: null }) });
    assert.equal(w.status, 0, w.out);
    assert.match(w.out, /dry run: nothing generated/);
  });
});

test('(d) a cast of none is refused with exit 2, before anything else', () => {
  withTmp((dir) => {
    const w = sceneWeek({ cast: castOf(dir, 0, true), household: household(dir, {}) });
    assert.equal(w.status, 2, w.out);
    assert.match(w.out, /at least one child/);
  });
});

test('(e) scenes.mode off is a timer with nothing to do, not a failing one', () => {
  withTmp((dir) => {
    const w = sceneWeek({ household: household(dir, { mode: 'off' }) });
    assert.equal(w.status, 0, w.out);
    assert.match(w.out, /scenes\.mode is off: nothing to draw/);
  });
});

test('(e) allowlists are validated before spend: an unknown id, and a subset that leaves a gap', () => {
  withTmp((dir) => {
    const unknown = sceneWeek({ household: household(dir, { settings: ['no-such-setting'] }) });
    assert.equal(unknown.status, 2, unknown.out);
    assert.match(unknown.out, /'no-such-setting', which is not an id in tools\/scene-settings\.json/);

    const summer = SETTINGS.find((s) => s.season.length > 0 && s.season.every((m) => m >= 6 && m <= 8));
    assert.ok(summer, 'a summer-only setting exists');
    const gap = sceneWeek({
      household: household(dir, { styles: ['house'], settings: [summer.id] }),
      args: ['--week', '2027-W03'],
    });
    assert.equal(gap.status, 2, gap.out);
    assert.match(gap.out, /nothing to draw/);
    assert.match(gap.out, /household's allowlists/);
  });
});

test('(e) over the weekly budget is exit 3, which the timer does not retry', () => {
  withTmp((dir) => {
    const w = sceneWeek({ household: household(dir, { weeklyBudgetUsd: 0.01 }) });
    assert.equal(w.status, 3, w.out);
    assert.match(w.out, /budget {2}: spent \$[\d.]+ of \$0\.01 this week, this run \$[\d.]+ \(pictures \$[\d.]+, finder \$[\d.]+, writer \$[\d.]+(?:, director \$[\d.]+)?\) {2}— OVER BUDGET/);
    const unit = readFileSync('stacks/wall/systemd/scene-week.service', 'utf8');
    assert.match(unit, /^RestartPreventExitStatus=1 3$/m);
  });
});

test('an uncapped household says so on the dry run', () => {
  withTmp((dir) => {
    const w = sceneWeek({ household: household(dir, { weeklyBudgetUsd: null }) });
    assert.equal(w.status, 0, w.out);
    assert.match(w.out, /^budget {2}: uncapped$/m);
  });
});

test('the finder follows the drawing provider until the household names one, and claude costs no fal', () => {
  withTmp((dir) => {
    const capped = { weeklyBudgetUsd: 100 };
    const unset = sceneWeek({ household: household(dir, capped) });
    assert.equal(unset.status, 0, unset.out);
    assert.match(unset.out, /^finder {2}: fal$/m);
    assert.doesNotMatch(unset.out, /finder \$0\.000,/);

    const nous = sceneWeek({ household: household(dir, { weeklyBudgetUsd: null }), args: ['--provider', 'nous'] });
    assert.equal(nous.status, 0, nous.out);
    assert.match(nous.out, /^finder {2}: nous$/m);

    // A dry run never asks the CLI: the line names the door and the projection drops to nothing.
    const claude = sceneWeek({ household: household(dir, { ...capped, finder: 'claude' }) });
    assert.equal(claude.status, 0, claude.out);
    assert.match(claude.out, /^finder {2}: claude {2}\(\S+, on this host's Claude login\)$/m);
    assert.match(claude.out, /finder \$0\.000,/);

    const flag = sceneWeek({ household: household(dir, { ...capped, finder: 'claude' }), args: ['--finder', 'fal'] });
    assert.match(flag.out, /^finder {2}: fal$/m);
  });
});

// --- A model on trial (2026-11-13) ---------------------------------------------------------------
// `trial` is what keeps an unmeasured model out of the timer: a model that draws four children
// produces a picture that LOOKS like a scene, so only a person naming it may draw on it.

test('a model on trial is never chosen for a family; only a person naming it reaches it', () => {
  const r = spawnSync('python3', ['-c', [
    'import sys, json',
    'sys.path.insert(0, "tools")',
    'import fal_api',
    // A stand-in, so the rule is tested whether or not a real model is on trial this month.
    'fal_api.MODELS["test/on-trial/edit"] = {"price": 0.01, "trial": True, "styles": ("illustration", "anime", "render")}',
    'trial = [m for m, spec in fal_api.MODELS.items() if spec.get("trial")]',
    'fams = sorted({f for spec in fal_api.MODELS.values() for f in spec["styles"]})',
    'chosen = sorted({m for f in fams for m in fal_api.allowed_for(f)})',
    'print(json.dumps({"trial": trial, "chosen": chosen, "defaults": list(fal_api.DEFAULT_FOR_FAMILY.values())}))',
  ].join('\n')], { encoding: 'utf8', env: cleanEnv({}) });
  assert.equal(r.status, 0, r.stderr);
  const got = JSON.parse(r.stdout) as { trial: string[]; chosen: string[]; defaults: string[] };
  assert.ok(got.trial.includes('test/on-trial/edit'), r.stdout);
  for (const m of got.trial) {
    assert.ok(!got.chosen.includes(m), `${m} is on trial and allowed_for offers it`);
    assert.ok(!got.defaults.includes(m), `${m} is on trial and is a family default`);
  }
});

test('--model draws every brief on the named model and puts it in the id; an unknown one is refused', () => {
  withTmp((dir) => {
    const hh = household(dir, { weeklyBudgetUsd: 100 });
    const named = sceneWeek({ household: hh, args: ['--model', 'openai/gpt-image-2.5/flare/edit'] });
    assert.equal(named.status, 0, named.out);
    const candidates = named.out.split('\n').filter((l) => l.startsWith('candidate: '));
    assert.ok(candidates.length > 0, named.out);
    for (const line of candidates) {
      assert.match(line, /-gpt25 {2}\(openai\/gpt-image-2\.5\/flare\/edit\)$/);
    }
    const unknown = sceneWeek({ household: hh, args: ['--model', 'fal-ai/not-a-scene-model/edit'] });
    assert.equal(unknown.status, 2, unknown.out);
    assert.match(unknown.out, /--model takes a fal scene model/);
  });
});

test('the timer wrapper reports a missing env file as 2 (retry), never as 1 (a refusal)', () => {
  withTmp((dir) => {
    const r = spawnSync('bash', ['tools/scene-week-timer.sh', '--dry-run', '--no-context'], {
      encoding: 'utf8',
      env: cleanEnv({ OP_SERVICE_ACCOUNT_TOKEN: 'not-a-token', SCENE_OP_ENV_FILE: join(dir, 'missing.env') }),
    });
    assert.equal(r.status, 2, `${r.stdout}${r.stderr}`);
    assert.match(r.stderr, /missing\.env is missing/);
  });
});

test('no scene tool names a 1Password vault: the references live in the gitignored tools/op.env', () => {
  for (const f of ['tools/scene-week.py', 'tools/fal_api.py', 'tools/gen-scene.py', 'tools/scene-regions.py',
    'tools/edit-avatar.py', 'tools/scene-week-timer.sh', 'tools/op.env.example']) {
    assert.doesNotMatch(readFileSync(f, 'utf8'), /op:\/\/[A-Z]/, `${f} carries a real op:// reference`);
  }
});

// --- Written activities (scenes.activities, 2026-10-12) ------------------------------------------
// No test here calls the writer: there is no key in any child's environment, every scene-week
// run is a dry run, and the writer's own guardrails, freeze, reuse and fallback are covered with a
// fake writer by `python3 tools/scene_activity_writer.py --selftest` (npm run verify:activities).

const WRITTEN_SET = {
  scene_id: 'test',
  source: 'written',
  shared: false,
  lines: [
    { do: 'teaching a hedgehog to juggle acorns', kind: 'animal' },
    { do: 'building a tiny bridge of twigs for marching beetles', kind: 'building' },
    { do: 'conducting a choir of frogs with a reed', kind: 'music' },
  ],
};

test('written mode: the dry run says the set is written at draw time, and writes nothing', () => {
  withTmp((dir) => {
    const acts = join(dir, 'acts');
    const w = sceneWeek({ household: household(dir, { activities: 'written' }), activitiesDir: acts });
    assert.equal(w.status, 0, w.out);
    assert.match(w.out, /^activities: written at draw time$/m);
    assert.match(w.out, /dry run: nothing generated, nothing registered, nothing spent/);
    assert.equal(existsSync(acts), false, 'a dry run must not write (or pay for) a set');
  });
});

test('written mode: a frozen set is shown on the dry run, phrased as the prompt will say it', () => {
  withTmp((dir) => {
    const acts = join(dir, 'acts');
    const hh = household(dir, { activities: 'written' });
    const first = sceneWeek({ household: hh, activitiesDir: acts, args: ['--week', '2026-W43'] });
    const id = /^id {6}: (\S+)$/m.exec(first.out)?.[1];
    assert.ok(id, first.out);
    mkdirSync(acts);
    writeFileSync(join(acts, `${id}.json`), JSON.stringify({ ...WRITTEN_SET, scene_id: id }));
    const w = sceneWeek({ household: hh, activitiesDir: acts, args: ['--week', '2026-W43'] });
    assert.equal(w.status, 0, w.out);
    assert.match(w.out, /^activities: written, frozen in .*\.json$/m);
    assert.match(w.out, /The child from portrait 1 is teaching a hedgehog to juggle acorns\./);
  });
});

// The projection's "this run" figure, as printed. Three decimals: the writer is a fifth of a cent.
function thisRun(out: string): { total: number; writer: number } {
  const m = /this run \$([\d.]+) \(pictures \$[\d.]+, finder \$[\d.]+, writer \$([\d.]+)(?:, director \$[\d.]+)?\)/.exec(out);
  assert.ok(m, out);
  return { total: Number(m[1]), writer: Number(m[2]) };
}

test('the budget projection pays for the activity writer only when it will run', () => {
  withTmp((dir) => {
    const acts = join(dir, 'acts');
    const args = ['--week', '2026-W43'];
    const table = sceneWeek({ household: household(dir, { activities: 'table', weeklyBudgetUsd: 100 }), args });
    assert.equal(table.status, 0, table.out);
    const hh = household(dir, { activities: 'written', weeklyBudgetUsd: 100 });
    const unwritten = sceneWeek({ household: hh, activitiesDir: acts, args });
    assert.equal(unwritten.status, 0, unwritten.out);
    const t = thisRun(table.out);
    const u = thisRun(unwritten.out);
    assert.equal(t.writer, 0);
    // The director has not been asked yet on a dry run, so its call is projected on its own line.
    assert.match(table.out, /, director \$0\.002\)/);
    // Two pictures a run, each its own brief, so two writer calls (2026-10-28).
    assert.equal(u.writer, 0.004);
    assert.ok(u.total > t.total, `${u.total} > ${t.total}`);
    assert.equal(Math.round((u.total - t.total) * 1000), 4);

    const ids = [...unwritten.out.matchAll(/^id {6}: (\S+)$/gm)].map((m) => m[1]);
    assert.equal(ids.length, 2, unwritten.out);
    mkdirSync(acts);
    for (const id of ids) writeFileSync(join(acts, `${id}.json`), JSON.stringify({ ...WRITTEN_SET, scene_id: id }));
    const frozen = sceneWeek({ household: hh, activitiesDir: acts, args });
    assert.equal(frozen.status, 0, frozen.out);
    assert.match(frozen.out, /^activities: written, frozen in /m);
    assert.equal(thisRun(frozen.out).total, t.total);
  });
});

test('the Wednesday run is its own id, and the rotation director is never projected', () => {
  withTmp((dir) => {
    const wed = sceneWeek({ household: household(dir, {}), args: ['--week', '2026-W43b'] });
    assert.equal(wed.status, 0, wed.out);
    assert.match(wed.out, /^id {6}: 2026w43b-/m);
    assert.match(wed.out, /the director chooses at run time/);
    const rot = sceneWeek({ household: household(dir, { director: 'rotation' }), args: ['--week', '2026-W43b'] });
    assert.equal(rot.status, 0, rot.out);
    assert.doesNotMatch(rot.out, /director/);
  });
});

test('a frozen director decision is used, and its setting wins over the rotation', () => {
  withTmp((dir) => {
    const where = join(dir, 'director');
    mkdirSync(where);
    writeFileSync(join(where, '2026-W43b.json'), JSON.stringify({
      run: '2026-W43b', source: 'director', setting: SNOWY_HILL, style: 'house',
      camera: 'close-front', premise: 'plain', why: 'a test decision',
    }));
    const w = sceneWeek({ household: household(dir, {}), directorDir: where, args: ['--week', '2026-W43b'] });
    assert.equal(w.status, 0, w.out);
    assert.match(w.out, /director: a test decision/);
    assert.match(w.out, /^id {6}: 2026w43b-snowy-hill/m);
    assert.match(w.out, /^setting : snowy-hill$/m);
  });
});

test('two pictures a run: two places, both on the default model; a forced --setting is still a comparison pair', () => {
  withTmp((dir) => {
    const w = sceneWeek({ household: household(dir, {}), args: ['--week', '2026-W43b'] });
    assert.equal(w.status, 0, w.out);
    const settings = [...w.out.matchAll(/^setting : (\S+)$/gm)].map((m) => m[1] ?? '');
    assert.equal(settings.length, 2, w.out);
    assert.notEqual(settings[0], settings[1]);
    const cands = [...w.out.matchAll(/^candidate: (\S+)  \((\S+)\)$/gm)].map((m): [string, string] => [m[1] ?? '', m[2] ?? '']);
    assert.equal(cands.length, 2, w.out);
    const a: [string, string] = cands[0] ?? ['', ''];
    const b: [string, string] = cands[1] ?? ['', ''];
    assert.ok(a[0].includes(settings[0] ?? '?') && b[0].includes(settings[1] ?? '?'), w.out);
    // Two briefs need no second model to tell them apart (they did until 2026-11-13).
    assert.deepEqual([a[1], b[1]], ['openai/gpt-image-2.5/flare/edit', 'openai/gpt-image-2.5/flare/edit']);
    assert.notEqual(a[0], b[0], 'two ids');

    // ONE brief offered twice is the case that still needs two models, or it is one picture.
    const forced = sceneWeek({ household: household(dir, {}), args: ['--week', '2026-W43b', '--setting', 'snowy-hill'] });
    assert.equal(forced.status, 0, forced.out);
    assert.equal([...forced.out.matchAll(/^id {6}: /gm)].length, 1, forced.out);
    assert.deepEqual([...forced.out.matchAll(/^candidate: (\S+)/gm)].map((m) => m[1]),
      ['2026w43b-snowy-hill-gpt25', '2026w43b-snowy-hill-gpt']);
  });
});

test('a frozen pair of decisions draws two pictures, each in its own place and style', () => {
  withTmp((dir) => {
    const where = join(dir, 'director');
    mkdirSync(where);
    const one = { setting: SNOWY_HILL, style: 'house', camera: 'close-front', premise: 'plain', why: 'the first idea' };
    const two = {
      setting: { id: 'ski-lodge', season: [], setting: 'a wooden ski lodge at the foot of a snowy slope, a fire in a stone hearth, big windows onto the runs', crowd: 'skiers stamping snow off their boots, a cat by the fire, mugs of cocoa', tags: ['snow', 'indoor'], invented: true },
      style: 'anime', camera: 'eye-level', premise: 'plain', why: 'the second idea',
    };
    writeFileSync(join(where, '2026-W43b.json'), JSON.stringify({
      run: '2026-W43b', source: 'director', decisions: [one, two], why: 'the first idea',
    }));
    const w = sceneWeek({ household: household(dir, {}), directorDir: where, args: ['--week', '2026-W43b'] });
    assert.equal(w.status, 0, w.out);
    assert.match(w.out, /director: the first idea/);
    assert.match(w.out, /director: the second idea/);
    assert.match(w.out, /^setting : ski-lodge {2}\(invented by the director\)$/m);
    // Both on the default model, an illustration style and an anime one alike: the run's two
    // pictures are two briefs, and nothing forces them onto two models any more (2026-11-13).
    assert.deepEqual([...w.out.matchAll(/^candidate: (\S+)/gm)].map((m) => m[1]),
      ['2026w43b-snowy-hill-gpt25', '2026w43b-ski-lodge-gpt25']);
  });
});

test('table mode: the dry run says the table deals the activities', () => {
  withTmp((dir) => {
    const w = sceneWeek({ household: household(dir, { activities: 'table' }) });
    assert.equal(w.status, 0, w.out);
    assert.match(w.out, /^activities: table \(picked at draw time/m);
  });
});

test('gen-scene --activities-file replaces the table pick, phrased like it; a bad set is refused', () => {
  withTmp((dir) => {
    const file = join(dir, 'set.json');
    writeFileSync(file, JSON.stringify(WRITTEN_SET));
    const r = genScene('--print-prompt', EXAMPLE_CAST, ['--activities-file', file]);
    assert.equal(r.status, 0, r.stderr);
    assert.match(r.stdout, /Each of them is doing something different:\n {2}- The child from portrait 1 is teaching a hedgehog to juggle acorns\.\n/);
    assert.notEqual(r.stdout, readFileSync(FIXTURE, 'utf8'));

    const shared = join(dir, 'shared.json');
    writeFileSync(shared, JSON.stringify({
      ...WRITTEN_SET,
      shared: true,
      lines: [{ do: '{all_of_them} pulling a giant turnip out of the ground', kind: 'garden' }],
    }));
    const s = genScene('--print-prompt', EXAMPLE_CAST, ['--activities-file', shared]);
    assert.equal(s.status, 0, s.stderr);
    assert.match(s.stdout, /The three of them together: all three pulling a giant turnip out of the ground\./);

    // Re-validated at draw time: a hand-edited file cannot carry an upside-down child.
    const bad = join(dir, 'bad.json');
    writeFileSync(bad, JSON.stringify({
      ...WRITTEN_SET,
      lines: [{ do: 'doing a handstand on a stump', kind: 'gym' }, ...WRITTEN_SET.lines.slice(1)],
    }));
    const b = genScene('--print-prompt', EXAMPLE_CAST, ['--activities-file', bad]);
    assert.notEqual(b.status, 0);
    assert.match(b.stderr, /upside down/);
  });
});

test('five children: the thin table is a warning in written mode and still a refusal in table mode', () => {
  withTmp((dir) => {
    const c = JSON.parse(readFileSync(EXAMPLE_CAST, 'utf8'));
    c.children = [...c.children,
      { ...c.children[1], slot: 4, height_cm: 110 }, { ...c.children[2], slot: 5, height_cm: 95 }];
    const five = join(dir, 'cast5.json');
    writeFileSync(five, JSON.stringify(c));
    const written = sceneWeek({ cast: five, household: household(dir, { activities: 'written' }) });
    assert.equal(written.status, 0, written.out);
    assert.match(written.out, /warning: .*it needs 5, one per child/);
    const table = sceneWeek({ cast: five, household: household(dir, { activities: 'table' }) });
    assert.equal(table.status, 2, table.out);
    assert.match(table.out, /it needs 5, one per child/);
  });
});
