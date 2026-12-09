# Configuration

One file, `.github/mc-bump.yml`, in your mod's repository. It is the only thing
that parses the config, so a value can never mean two different things depending
on which part of the pipeline reads it.

Only `loader`, `mod.id` and `mod.metadata` are required. Everything below shows
its default.

```yaml
loader: fabric                     # the only implementation, for now

mod:
  id: my-mod                       # the id the loader announces
  package: com.example             # informational
  metadata: src/main/resources/fabric.mod.json
  mixins: src/main/resources/my-mod.mixins.json    # optional

minecraft:
  channels: [release]              # release, rc, pre, snapshot

workflows:
  ci: true
  auto-update: true
  release: true
  unit-tests: true
  gametest:
    enabled: false
    blocking: false
  datagen:
    enabled: false                 # only for a mod that commits its datagen output
    blocking: true

version:
  format: "{mc}-{mod}"             # or "{mod}+mc{mc}", "{mod}-{mc}", "{mod}"
  tag: "v{version}"

tests:
  unit:
    source: src/test/java
    task: test
    require-non-empty: true        # an empty src/test is a green proving nothing

  matrix:
    enabled: true
    parallel: true                 # one GitHub job per version

  datagen:
    task: ""                       # empty: the loader's (runDatagen on Fabric)
    output: src/main/generated

  server:
    boot-timeout: 900
    stop-timeout: 60
    expect: []                     # see Proving the mod works
    expect-count: []
    fatal-extra: []                # added to the loader's own signatures
    report: []                     # log lines copied into the pull request

release:
  stores: [modrinth, curseforge]
  channels: [release]              # which Minecraft channels get published
  branch-prefix: chore/mc-
  artifact-retention-days: 30

notify:
  assignee: ""                     # who gets the failure issue
  label: ci-failure
  keep-branch: true
  on-pull-request: false
  log-tail: 100                    # log lines per <details> block
```

<details>
<summary>@v1 (deprecated)</summary>

> **Deprecated: do not use `@v1`.** The v1 line is no longer maintained. Move to `@v2`: a v1 config runs on it unchanged, see [Migrating](Migrating#from-v1-to-v2).

There is no `minecraft` section and no `release.channels`. Both are **unknown
keys** there, and refused as such.

</details>

## Validation is strict on purpose

A config that is subtly wrong does not crash. It produces a **green pipeline
testing the wrong thing**, which is the exact failure mc-bump exists to prevent.
So:

- an unknown key is an error naming the key, **including a nested one**. A typo
  in `tests.server.expct` used to be silently ignored.
- a string where a boolean belongs is an error;
- a negative or zero timeout is an error;
- an unknown store is an error;
- a `mod.id` the loader cannot turn into a log pattern is an error **at load
  time**, not in the middle of a rewrite;
- an embedded newline in any string is an error, see
  [below](#why-every-string-must-be-a-single-line).

Check yours without pushing:

```bash
PYTHONPATH=../mc-bump python3 -m lib.config --json
```

---

## `loader`

**Required.** `fabric` is the only implementation today.

## `mod`

| Key | Default | Meaning |
|---|---|---|
| `id` | **required** | The id the loader announces in its inventory line. Validated against the Fabric spec: lowercase letters, digits, `-` and `_`, 2 to 64 characters. |
| `package` | `""` | Informational. Nothing reads it. |
| `metadata` | **required** | Path to `fabric.mod.json`. Rewritten by an update. |
| `mixins` | `""` | Path to the mixin config. When set, its `compatibilityLevel` follows the Java version. |

`mod.id` is what the server test looks for, but not naïvely. Fabric Loader prints
the mods it loaded as an indented tree, and the test anchors on that dash-space
prefix rather than on the bare id, which also appears in every classpath dump and
stack trace.

## `minecraft`

| Key | Default | Meaning |
|---|---|---|
| `channels` | `[release]` | Which Minecraft versions the auto-update follows. |

The channel is read from the Mojang version id, since Mojang's manifest types
pre-releases, release candidates and snapshots all as `snapshot`:

| Channel | Example ids |
|---|---|
| `release` | `26.2`, `1.21.11` |
| `rc` | `26.2-rc-1`, `1.21.11-rc1` |
| `pre` | `26.2-pre-1`, `1.21.11-pre1` |
| `snapshot` | `26.2-snapshot-1`, `25w45a` |

The auto-update targets the **newest** version, by release time, among the
channels listed, and **only** those. `[release, rc]` moves to `26.2-rc-1` as soon as
it is out, then to `26.2` when it ships. `[snapshot]` alone never targets a
release.

Following a channel does not publish it: that is
[`release.channels`](#release). An unknown channel, or an empty list, is an
error.

A version forced through the `minecraft-version` input, or on the command line,
is targeted whatever its channel.

<details>
<summary>@v1 (deprecated)</summary>

> **Deprecated: do not use `@v1`.** The v1 line is no longer maintained. Move to `@v2`: a v1 config runs on it unchanged, see [Migrating](Migrating#from-v1-to-v2).

No channels: the auto-update always targets the latest Minecraft **release**.
Forcing a release candidate or a snapshot through `minecraft-version` is not
supported, see [Versions and compatibility](Versions-and-compatibility#release-candidates-and-snapshots).

</details>

## `workflows`

Switches. A pipeline whose switch is `false` reads the config, says so in the job
summary, and stops. The workflow file can stay in place.

| Key | Default | Meaning |
|---|---|---|
| `ci` | `true` | The whole CI pipeline. |
| `auto-update` | `true` | The weekly Minecraft update. |
| `release` | `true` | Publishing and tagging. |
| `unit-tests` | `true` | The JUnit job inside CI. |
| `gametest.enabled` | `false` | A real Minecraft client on a virtual display (OpenGL and Vulkan in software). Slow, flaky. |
| `gametest.blocking` | `false` | Does a failing gametest fail the run. |
| `datagen.enabled` | `false` | Regenerate the committed datagen output and compare it. See [`tests.datagen`](#testsdatagen). |
| `datagen.blocking` | `true` | Does stale generated data fail the CI run. Never blocking in the auto-update. |

A non-blocking gametest still **reports**: it lands in the pull request table and
in the job summary. That is the point, since an unrun test rots silently. It just
does not veto, and it does not open a failure issue on its own. Crying wolf for a
test you declared non-blocking would train everyone to ignore the issues.

## `version`

| Key | Default | Meaning |
|---|---|---|
| `format` | `"{mc}-{mod}"` | The `mod_version` template. |
| `tag` | `"v{version}"` | The release tag, from the resulting `mod_version`. |

`{mod}` is **required**, it is the part a release actually chooses. `{mc}` is
optional: a mod that does not put Minecraft in its version number simply leaves
it out, and `mod_version` is then never rewritten by an update.

Common shapes:

| `format` | `mod_version` for 26.1 + 26.1.1, mod 1.1.0 |
|---|---|
| `{mc}-{mod}` | `26.1.x-1.1.0` |
| `{mod}+mc{mc}` | `1.1.0+mc26.1.x` |
| `{mod}-{mc}` | `1.1.0-26.1.x` |
| `{mod}` | `1.1.0` |

More on what goes in the `{mc}` half:
[Versions and compatibility](Versions-and-compatibility#the-jar-name-says-what-was-tested).

A `mod_version` that does not match `format` is an **error**, not a warning. The
previous behaviour, warn and then leave the file alone, produced a jar whose name
silently disagreed with what was tested.

## `tests.unit`

| Key | Default | Meaning |
|---|---|---|
| `source` | `src/test/java` | Where the tests live. |
| `task` | `test` | The Gradle task. |
| `require-non-empty` | `true` | Fail when `source` holds no `.java` file. |

`gradlew test` on a project with no test source set passes with zero tests, which
is a green proving nothing. Refusing is the whole reason `require-non-empty`
exists. If your mod genuinely has no unit tests, set
`workflows.unit-tests: false`. That is an honest "we do not run any", where an
empty green is a lie.

## `tests.matrix`

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Build and boot every claimed version. |
| `parallel` | `true` | One GitHub job per version instead of a sequential loop. |

`parallel` is a wall-time knob only: three claimed versions cost one build
instead of three in series, and a version failing never hides the state of the
others (`fail-fast: false`). Knowing whether 26.1 broke *too* is what tells a
dependency bump apart from a code bug.

The `auto-update` matrix stays **sequential regardless**, because the escalation
ladder replays the whole matrix after each bump.

## `tests.datagen`

For a mod that **commits** what `runDatagen` produces. The jar ships those
files, and nothing regenerates them: a datagen forgotten after a change, or one
that changed under the mod, builds, boots and passes every other test.

With `workflows.datagen.enabled`, the CI runs the task and fails when the
output directory no longer matches what is committed: files added, removed or
modified, listed in the report. In the auto-update pull request the same check
is a **non blocking** row: the committed data keeps working on the new version,
and whether a regeneration is right is for a human to decide.

| Key | Default | Meaning |
|---|---|---|
| `task` | `""` | Gradle task. Empty means the loader's: `runDatagen` on Fabric. |
| `output` | `src/main/generated` | Directory compared, relative to the mod. |

The comparison is `git status`, so `.gitignore` applies: ignore the datagen's
own bookkeeping (`src/main/generated/.cache/` on Fabric), or every run differs.

## `tests.server`

| Key | Default | Meaning |
|---|---|---|
| `boot-timeout` | `900` | Seconds before giving up on startup. |
| `stop-timeout` | `60` | Seconds before force-killing the JVM. |
| `expect` | `[]` | Phrases that must appear in the log. |
| `expect-count` | `[]` | Numbers your mod reports, checked against your source. |
| `fatal-extra` | `[]` | Extra failure signatures, added to the loader's own. |
| `report` | `[]` | Log lines copied into the pull request. Never fails anything. |

`expect`, `expect-count` and `report` have a page of their own:
**[Proving the mod works](Proving-the-mod-works)**.

The loader already contributes its own fatal signatures. For Fabric:
`Mixin apply failed`, `Failed to load mod`, `Could not execute entrypoint`,
`A potential solution has been determined`, `Incompatible mod set`.
`fatal-extra` adds to that list, it does not replace it. The entries are globs,
like everything else matched against the log.

## `release`

| Key | Default | Meaning |
|---|---|---|
| `stores` | `[modrinth, curseforge]` | Where to publish. Known: `modrinth`, `curseforge`, `github`. |
| `channels` | `[release]` | Which Minecraft channels may be published, see [`minecraft`](#minecraft). |
| `branch-prefix` | `chore/mc-` | The auto-update branch is `<prefix><minecraft version>`. |
| `artifact-retention-days` | `30` | How long the logs and reports are kept. |

A store listed here makes its token **required**: the release pipeline refuses up
front when `MODRINTH_TOKEN` or `CURSEFORGE_TOKEN` is empty. Publishing to one
store only is `stores: [modrinth]`.

`github` is the exception: it needs no token and no Gradle task. It creates a
**GitHub release** on the release tag, with the jars from `build/libs` attached
— the mod jar and, when the build script asks for one
(`java { withSourcesJar() }`), the sources jar. The body is the same
compatibility table the tag annotation carries, followed by the notes GitHub
generates from the commits. It is opt-in: add it, the default list does not have
it.

```yaml
release:
  stores: [modrinth, curseforge, github]
```

### Publishing a release candidate or a snapshot

By default only a `minecraft_version` in the `release` channel is published.
Merging an update to `26.2-rc-1` with `channels: [release]` runs the release
pipeline, which says so in its summary and publishes nothing; the job stays
green, since there was nothing wrong to report.

List the channel to publish it:

```yaml
minecraft:
  channels: [release, rc]
release:
  channels: [release, rc]
```

A published non-release is labelled as such:

| Channel | `-Prelease_type` passed to the upload tasks | GitHub release |
|---|---|---|
| `release` | `release` | release |
| `rc`, `pre` | `beta` | pre-release |
| `snapshot` | `alpha` | pre-release |

The upload tasks belong to your build script, so reading the property is up to
it, see [Getting Started](Getting-Started#gradle-tasks).

<details>
<summary>@v1 (deprecated)</summary>

> **Deprecated: do not use `@v1`.** The v1 line is no longer maintained. Move to `@v2`: a v1 config runs on it unchanged, see [Migrating](Migrating#from-v1-to-v2).

`release.channels` does not exist. Whatever `minecraft_version` is merged gets
published as a release, with no `-Prelease_type`, and the GitHub release is never
marked as a pre-release.

</details>

## `notify`

| Key | Default | Meaning |
|---|---|---|
| `assignee` | `""` | GitHub login that gets the failure issue and the update PR. Empty means nobody. |
| `label` | `ci-failure` | Label put on the failure issue. Created if missing. |
| `keep-branch` | `true` | Keep the auto-update branch after a failure. |
| `on-pull-request` | `false` | Open a failure issue for a pull request run too. |
| `log-tail` | `100` | Log lines per collapsible block in the issue and the PR. |

`on-pull-request` defaults to `false` because the pull request already shows its
own red checks, and opening an issue as well is noise. Turn it on for a
repository where pull requests come from forks and the author never looks at the
Actions tab.

The failure issue title is **deterministic**, so a re-run comments on the
existing issue instead of opening a duplicate. The auto-update titles it by
Minecraft release instead (`[auto] Minecraft 26.4 — …`) and reopens it if it was
closed; see [Pipelines](Pipelines#what-the-pull-request-looks-like).

---

## Why every string must be a single line

Every string in this config can end up in `$GITHUB_OUTPUT`, where a newline opens
a second `key=value` line. GitHub keeps the last occurrence of a key, so a
`notify.label` spelled as a block scalar could rewrite `ci` or `release` and
branch the pipeline on a forged value.

The emitter quotes such values; the schema refuses them at the source, where the
error can still name the key.
