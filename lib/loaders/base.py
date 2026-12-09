"""The mod loader seam.

Everything that knows what "Fabric" is lives behind this interface, so adding
NeoForge means writing one more implementation next to fabric.py and nothing
else. What is NOT here is deliberate: resolving Minecraft versions, computing
compatibility bounds and naming a jar are the same problem on every loader, and
they live in versions.py.

Three kinds of loader specific knowledge:

    resolution   which loader/API/build plugin versions match a Minecraft version,
                 whether the loader supports it at all, and whether a failed
                 build is the build plugin's fault
    metadata     the file that declares the mod and its dependency ranges, and the
                 syntax of those ranges
    runtime      the gradle task that boots a server, and what a loaded mod looks
                 like in the log
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ..gradle import ModPaths


@dataclass(frozen=True)
class Resolved:
    """What upstream offers for one Minecraft version.

    `loader` and `api` are AVAILABILITY probes: an update freezes them and writes
    neither, so that a red matrix has one suspect (Minecraft) instead of three.
    Only `buildtool` is written, because it is the gradle plugin rather than
    something that ships in the jar.
    """

    loader: str | None = None
    api: str | None = None
    buildtool: str | None = None
    #: the Gradle wrapper version the build plugin needs, None without a wrapper
    gradle: str | None = None
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return bool(self.loader and self.api)


@dataclass(frozen=True)
class BuildEnv:
    """What the mod builds WITH today: its build plugin, its Gradle wrapper, Java.

    The toolchain only moves when the target Minecraft version needs more than
    this. None means unknown.
    """

    buildtool: str | None = None
    gradle: str | None = None
    java: int | None = None


@dataclass(frozen=True)
class Rung:
    """One step of the escalation ladder, least invasive first."""

    gradle_key: str
    flag: str
    label: str


class Loader(ABC):
    #: value of `loader:` in .github/mc-bump.yml
    name: str

    #: gradle.properties keys this loader owns, by role
    #: {"loader": ..., "api": ..., "buildtool": ...}
    gradle_keys: dict[str, str]

    # -- resolution --------------------------------------------------------
    @abstractmethod
    def resolve(
        self,
        minecraft_version: str,
        pin_buildtool: str | None = None,
        env: BuildEnv = BuildEnv(),
    ) -> Resolved:
        """Everything upstream publishes for this Minecraft version.

        Never raises for "not published yet": that is `Resolved.usable == False`,
        which the caller reports as a normal, retry-next-week outcome. Does raise
        when the toolchain the target needs cannot be built with: that one needs
        a human.
        """

    @abstractmethod
    def resolve_one(self, role: str, minecraft_version: str) -> str | None:
        """A single role, for the escalation ladder: one of escalation_rungs().

        Not the build plugin: it moves with the Gradle wrapper it needs, and only
        resolve() knows what the mod builds with today.
        """

    @abstractmethod
    def escalation_rungs(self) -> list[Rung]:
        """Frozen dependencies, ordered from the least to the most invasive."""

    # -- the build plugin rung ----------------------------------------------
    # Not a Rung: the build plugin is not a frozen dependency, it only moves when
    # the build failed INSIDE it, and it drags the Gradle wrapper along. A loader
    # that leaves both methods alone simply never gets that rung.
    def buildtool_failure(self, build_log: str) -> str | None:
        """Why this failed build is the build plugin's fault, or None.

        The answer is what the report quotes, typically the root exception. Be
        strict: a None sends the failure down the normal ladder, a false positive
        stops the ladder after the build plugin.
        """
        return None

    def newest_buildtool(self, minecraft_version: str, env: BuildEnv) -> Resolved | None:
        """The newest build plugin `env.java` can run, and the wrapper it needs.

        Only `buildtool`, `gradle` and `extra` matter. `buildtool` equal to
        `env.buildtool` means there is nothing newer. None: this loader has no
        build plugin rung.
        """
        return None

    # -- metadata ----------------------------------------------------------
    @abstractmethod
    def render_range(self, low: str, high: str) -> str:
        """The dependency range syntax. Equal bounds mean "pin exactly"."""

    @abstractmethod
    def read_depends(self, paths: ModPaths, key: str) -> str | None:
        """One dependency constraint from the mod metadata."""

    @abstractmethod
    def write_depends(self, paths: ModPaths, key: str, value: str, dry_run: bool) -> bool:
        """Rewrite one dependency constraint. True when the file changed."""

    @abstractmethod
    def depends_keys(self) -> dict[str, str]:
        """Map a gradle role to the metadata dependency key it constrains.

        {"loader": "fabricloader", "api": "fabric-api", "minecraft": "minecraft",
         "java": "java"}
        """

    @abstractmethod
    def write_java_version(self, paths: ModPaths, java: int, dry_run: bool) -> bool:
        """Propagate the Java level to every file that repeats it."""

    # -- runtime -----------------------------------------------------------
    def server_task(self) -> str:
        """Gradle task booting a dedicated server with the mod."""
        return "runServer"

    def client_gametest_task(self) -> str:
        return "runClientGameTest"

    def datagen_task(self) -> str:
        """Gradle task regenerating the data a mod commits (see lib/datagen.py)."""
        return "runDatagen"

    @abstractmethod
    def mod_loaded_pattern(self, mod_id: str) -> str:
        """Regex proving the mod was actually LOADED, not merely on the classpath.

        Grepping the bare mod id is not enough: it appears in every classpath dump,
        so the check passes on a mod the loader rejected.
        """

    def fatal_patterns(self) -> list[str]:
        """Log signatures that mean the run is a failure even if the server booted.

        Minecraft logs plenty of harmless WARNs, so this is a deliberate list of
        real failure signatures rather than a "grep for ERROR". The mod's own
        config adds to it through tests.server.fatal-extra; it never replaces it.
        """
        return ["Failed to load mod", "Incompatible mod set"]

    @abstractmethod
    def store_loader_name(self) -> str:
        """Loader name as Modrinth and CurseForge spell it."""
