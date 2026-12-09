# Troubleshooting

Every error mc-bump raises names what it did not like. This page groups them by
where they come from.

Reproduce almost all of them locally, without waiting for a pipeline:

```bash
MCB=../mc-bump
PYTHONPATH=$MCB python3 -m lib.config --json      # the config
python3 $MCB/scripts/headless-server-test.py      # the server test
python3 $MCB/scripts/mc-bump.py --dry-run         # the update
```

---

## Config

### `no .github/mc-bump.yml found in ... or any parent directory`

The script walks up from `$MOD_ROOT` or the cwd. You are outside your mod's
repository, or the file is not at `.github/mc-bump.yml`. Use `--root`, or set
`MOD_ROOT`.

### `unknown key 'x'. Known keys here: ...`

Exactly what it says, including for a nested key. This is deliberate: a typo in
`tests.server.expct` used to be silently ignored, which produces a green pipeline
testing the wrong thing.

### `'mod.metadata' is required in .github/mc-bump.yml`

Only three keys are required: `loader`, `mod.id`, `mod.metadata`.

### `tests.server.boot-timeout: expected a positive number, got -1`

Also `expected true or false`, `expected a string`, `expected a list`. The schema
checks types before anything runs.

### `notify.label: expected a single line`

Not a style rule. Every string here can end up in `$GITHUB_OUTPUT`, where a
newline opens a second `key=value` line, and GitHub keeps the **last** occurrence
of a key. A block scalar could therefore rewrite `ci` or `release` and branch the
pipeline on a forged value. Write it inline.

### `mod.id = 'My Mod' is not a valid Fabric mod id`

Lowercase letters, digits, `-` and `_`, 2 to 64 characters. This is checked at
**load** time, because an id the loader cannot turn into a log pattern makes the
server test unable to prove anything.

### `release.stores: unknown store(s) ...`

Known stores: `modrinth`, `curseforge`, `github`.

---

## Patterns

### `tests.server.expect[0]: use either a glob 'pattern' or a 'regex', not both`

One or the other. Same for `count-pattern` and `count-regex`.

### `the glob '...' has no <count>, so there is no number to read`

An `expect-count` entry has to say *where* the number is, as in
`"Registered <count> potions"`.

### `<count> only means something under 'expect-count'`

You used it in a plain `expect`. Drop it, or move the entry.

### `count-source '...' does not exist`

Relative to your mod's root. A typo, or a file that moved.

### A pattern that should match, but does not

Three things to check, in order:

1. **it is a glob, not a regex.** `Registered [0-9]+ potions` is a glob asking
   for one character from `0-9`, followed by a literal `]`, a literal `+`, and so
   on. Use `Registered * potions`, or switch to `regex:`.
2. **matching is line by line.** A `*` cannot cross a newline, so a pattern
   spanning two log lines never matches.
3. **matching is unanchored**, so you do *not* need to account for the timestamp
   and logger prefix, but you also cannot rely on `^`. Inside a `regex:`, `^` and
   `$` anchor to the **line**.

Iterate against a log you already have with
`python3 $MCB/scripts/headless-server-test.py`.

---

## The server test

### `my-mod does not appear in the loader's list of loaded mods`

The server booted, but the loader did not load your mod. Look for it in
`server-test.log`. Usually a mismatch between `mod.id` and the id in
`fabric.mod.json`, or the mod failed to build into the run classpath.

Note this checks the loader's **indented inventory line**, not any mention of the
id. A mod id appears in classpath dumps and Gradle warnings, so a mod that seems
to be "everywhere" in the log can still legitimately fail here.

### `the server booted Minecraft 26.1 while 26.2 was expected`

A stale build cache, a concurrent edit of `gradle.properties`, or a
`-Pminecraft_version` your `build.gradle` ignores. Check that your build script
reads `project.minecraft_version` rather than hardcoding a version.

Without this guard the whole matrix would happily boot the same version three
times and report green.

<details>
<summary>@v1 (deprecated)</summary>

> **Deprecated: do not use `@v1`.** The v1 line is no longer maintained. Move to `@v2`: a v1 config runs on it unchanged, see [Migrating](Migrating#from-v1-to-v2).

`the server booted Minecraft 26.3 Release Candidate 3 while 26.3-rc-3 was
expected`: v1 compares the id to the name Minecraft logs, and they only match for
releases. Release candidates and snapshots are not supported on v1, see
[Versions and compatibility](Versions-and-compatibility#release-candidates-and-snapshots).

</details>

### `cannot read the booted version from the log`

The server never reached its startup line, so it died earlier. The failure is
above in the log, and the last 200 lines are printed with the error.

### `fatal error detected in the log: ...`

A line matched the loader's failure signatures (for Fabric: `Mixin apply failed`,
`Failed to load mod`, `Could not execute entrypoint`, `A potential solution has
been determined`, `Incompatible mod set`) or one of your `fatal-extra` globs. Up
to ten matching lines are shown.

### `<your message>: '<pattern>' never appeared in the log`

An `expect` phrase is missing, so the callback never ran or the phrase changed.
The `message` you wrote is the first half, which is what it is for.

### `<your message>: 3 instead of 5`

An `expect-count` mismatch, naming **both** numbers. Either your source gained
registrations the runtime did not, or the runtime is reporting stale data.

Watch for the comment case: registrations named in a Javadoc do **not** count,
which is usually what a "the source says more than the log" mismatch turns out to
be.

### `<your message>: the mod never reported '...'`

The count pattern matched nothing in the **log**. Your mod did not print its
count line at all.

### The server hangs, then times out

Raise `tests.server.boot-timeout`, 900 seconds by default. A cold Gradle cache on
a fresh runner genuinely takes a while.

---

## The client gametest

### `Couldn't find matching GLX visual`, then `Vulkan is not supported: ... VK_KHR_surface`

The client found no render backend. From Minecraft 26.3 the client opens its
window through SDL3 and tries OpenGL, then Vulkan. SDL3 wants a 24-bit visual,
and `xvfb-run` starts an **8-bit** screen by default; Vulkan needs a driver that
can draw on X11. Older clients (GLFW) put up with the 8-bit screen, which is why
this only shows up on 26.3.

The pipelines provide both since the `virtual-display` action: a 24-bit Xvfb
screen with Mesa's software OpenGL (llvmpipe) and software Vulkan (lavapipe).
The `Show what the display offers` step prints what each stack found. To
reproduce locally or in your own workflow:

```bash
sudo apt-get install xvfb mesa-utils libgl1-mesa-dri mesa-vulkan-drivers libvulkan1
xvfb-run -a -s "-screen 0 1920x1080x24 +extension GLX +render" ./gradlew runClientGameTest
```

### The gametest step stops after 30 minutes

A client that finds no backend, or waits on a screen, hangs rather than exits.
The step is cut at 30 minutes so the report and the screenshots still get
uploaded; look at `run/logs/` in the `gametest-artifacts` artifact.

---

## Updates

### exit code `2`, the loader does not support that Minecraft version yet

**Not a failure.** Fabric has not published a stable loader for that Minecraft
release yet. The weekly workflow says so in the job summary and retries next
week.

### exit code `3`, `--bump-*` had nothing newer

Also normal: that rung of the ladder cannot change anything, because the
dependency is already on the newest release for the current Minecraft version.

### `the build plugin fails on its own code and loom_version is already the newest release`

The new Minecraft version broke fabric-loom itself, and no fabric-loom release
your `java_version` can run fixes it yet. The ladder stopped there on purpose,
leaving the loader and its API frozen: they cannot fix a Loom that cannot set
Minecraft up. Wait for a fabric-loom release, then run the auto-update again
(`force: true` if the branch is already on that Minecraft version). See
[when the build plugin itself breaks](Versions-and-compatibility#when-the-build-plugin-itself-breaks).

### `the build plugin still fails on its own code with loom_version=...`

Same situation, one step later: the newest fabric-loom was tried, and the
whole matrix replayed with it, and Loom still throws. The draft pull request
keeps that newest Loom and its Gradle wrapper as the starting point.

### `mod_version = '1.1.0' does not match version.format = '{mc}-{mod}'`

Fix one of the two. mc-bump refuses to rewrite a version number it cannot read.
The previous behaviour, warn and then leave the file alone, produced a jar whose
name silently disagreed with what was tested.

### `version.format = '...': {mod} is required`

`{mod}` is the part a release actually chooses. `{mc}` is optional.

### `minecraft_version missing from gradle.properties`

Also `key 'mod_version' not found`. See the
[required keys](Getting-Started#gradleproperties).

### `no update state to revert (.mc-update-state.json not found)`

`--revert-compat` needs the snapshot an update writes. There is nothing to
revert.

### `.mc-update-state.json is for 26.2 but gradle.properties is on 26.1; refusing to revert`

A stale snapshot from another run. Delete it, or re-run the update.

---

## Network

### `HTTP 500 from ...` or `cannot reach ...`

Upstream is down. Re-run.

A **400** from Fabric meta is *not* an error. It is how Fabric says "I do not
know that Minecraft version", and it becomes exit code `2`.

### `no stable fabric-loom release in the 1.17 line`

The target Minecraft version needs that Loom line and Fabric's maven lists no
release of it yet, only snapshots. Retry later, or pin one with `--loom VERSION`.

### `every fabric-loom 1.17.x requires a newer Java than java_version 21`

Every release of the line the target needs was built for a newer Java than the
one this Minecraft version ships with. Pin an older Loom with `--loom VERSION`.

### `fabric-loom 1.18.1 requires Java >= 25, java_version is 21`

The Loom given to `--loom` cannot run on this Minecraft version's Java. Pick an
older one.

### The pull request says `unchanged, no toolchain known for Minecraft ...`

Not an error: the target is older than every entry of
[the toolchain table](Versions-and-compatibility#the-toolchain) (`1.14.4`), so
the build plugin and the wrapper are left as they are.

### The update moved Loom or Gradle further than you expected

The table says what Fabric built each version with when it came out, see
[where the table comes from](Versions-and-compatibility#where-the-table-comes-from).
If the target lists a newer line than yours, the update moves to it; if it is
wrong for your mod, pin the build plugin with `--loom VERSION`.

### `cannot read the toolchain table ...`

`lib/loaders/fabric_toolchain.json` in the mc-bump checkout is missing or broken.
That is a broken mc-bump, not a problem in your mod: re-run, or report it.

### `gradle-wrapper.properties: cannot read distributionUrl`

The target needs a newer Gradle, and your wrapper does not name a
`gradle-<version>-bin.zip` or `-all.zip` distribution mc-bump could rewrite.
Update it yourself with `./gradlew wrapper --gradle-version <version>`.

### `cannot reach https://services.gradle.org/...` or `unexpected checksum from ...`

Your wrapper pins a `distributionSha256Sum`, and the checksum of the new Gradle
could not be read from Gradle's site. Nothing was written: the update stops
before touching any file. Re-run.

---

## GitHub Actions

### The auto-update opens no pull request

Enable **Settings → Actions → Allow GitHub Actions to create and approve pull
requests**.

### Your `ci.yml` does not run on the update pull request

Expected. A pull request opened with the default `GITHUB_TOKEN` does not trigger
`pull_request` workflows. Harmless: `auto-update` already built and booted every
claimed version on that branch.

### `release.stores lists modrinth,curseforge but these secrets are empty: MODRINTH_TOKEN`

The store tokens are checked **before** the matrix, on purpose. Add the secret,
or drop the store from `release.stores`.

Check that `secrets: inherit` is in your caller workflow. Without it the reusable
workflow sees nothing.

### `minecraft_version=26.2 is not in supported_minecraft_versions=26.1,26.1.1: compatibility was never proven, refusing to publish`

You merged a **draft** pull request, one where the matrix failed. The revert
restored the old claims while the version bump stayed. Fix the mod, let the
matrix go green, then release.

### The release job says "already released, nothing to do"

The tag exists. Bump `mod_version` for a new release, since the tag carries it
and that is what makes it unique.

### A re-run says "`published/modrinth/v1.2.0` already exists, skipping"

Working as intended. Each store carries a marker tag, so re-running after a
partial failure uploads only what is missing instead of hitting *"version already
exists"* forever.

### `no Minecraft version to test`

`--list-test-versions` printed nothing, so `minecraft_version` and
`supported_minecraft_versions` are both empty or unparseable.

### The Actions tab is green but something failed

It should not be, and that is what the `verdict` job is for. The one legitimate
case is a **non-blocking gametest**: it ends green by design, and reports as a
warning plus a row in the failure table. Set `workflows.gametest.blocking: true`
if you want it to veto.

---

## Still stuck

Run the failing step locally, it is the same code:

```bash
python3 $MCB/scripts/test-matrix.py --minecraft <the version that failed>
```

then read `server-test-<version>.log`. If the answer is not there, open an issue
with that log and your `.github/mc-bump.yml`.
