"""gradle.properties, the Gradle wrapper, build logs and JSON metadata, over one mod repository.

Every path is carried by ModPaths rather than by module level constants: mc-bump
runs from its own checkout and edits SOMEONE ELSE'S repository, so "the repo" is
never the directory this file lives in.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .common import Failure, http_get


@dataclass(frozen=True)
class ModPaths:
    """Where the files mc-bump edits live inside the mod repository."""

    root: Path
    gradle_properties: Path
    metadata: Path
    mixins: Path | None
    state: Path
    gradle_wrapper: Path

    @classmethod
    def under(
        cls, root: Path, metadata: str, mixins: str | None = None
    ) -> "ModPaths":
        root = Path(root)
        return cls(
            root=root,
            gradle_properties=root / "gradle.properties",
            metadata=root / metadata,
            mixins=(root / mixins) if mixins else None,
            state=root / ".mc-update-state.json",
            gradle_wrapper=root / "gradle/wrapper/gradle-wrapper.properties",
        )

    def require(self) -> None:
        """Fail early and by name, rather than on a confusing read further down."""
        required = [self.gradle_properties, self.metadata]
        if self.mixins is not None:
            required.append(self.mixins)
        for path in required:
            if not path.exists():
                raise Failure(
                    f"{path} not found — run mc-bump from the mod repository, "
                    f"or fix the path in .github/mc-bump.yml"
                )


# --------------------------------------------------------------------------
# gradle.properties
# --------------------------------------------------------------------------
def read_property(text: str, key: str) -> str | None:
    match = re.search(rf"^{re.escape(key)}=(.*)$", text, re.MULTILINE)
    return match.group(1).strip() if match else None


def set_property(text: str, key: str, value: str) -> str:
    pattern = rf"^{re.escape(key)}=.*$"
    if not re.search(pattern, text, re.MULTILINE):
        raise Failure(f"key '{key}' not found in gradle.properties")
    # lambda so that \1, \g<...> etc. in the value are not interpreted
    return re.sub(pattern, lambda _: f"{key}={value}", text, count=1, flags=re.MULTILINE)


def split_supported(raw: str | None) -> list[str]:
    return [v.strip() for v in (raw or "").split(",") if v.strip()]


def write_preserving_final_newline(path: Path, original: str, new: str) -> None:
    """Write `new`, keeping the presence (or absence) of a final newline."""
    if original.endswith("\n") and not new.endswith("\n"):
        new += "\n"
    elif not original.endswith("\n"):
        new = new.rstrip("\n")
    path.write_text(new, encoding="utf-8")


# --------------------------------------------------------------------------
# The Gradle wrapper
# --------------------------------------------------------------------------
WRAPPER_DISTRIBUTION = re.compile(
    r"^(distributionUrl=.*gradle-)([0-9][0-9A-Za-z.\-]*?)(-(?:bin|all)\.zip)\s*$", re.MULTILINE
)
WRAPPER_CHECKSUM = re.compile(r"^distributionSha256Sum=.*$", re.MULTILINE)
GRADLE_DISTRIBUTIONS = "https://services.gradle.org/distributions"


def wrapper_gradle_version(text: str) -> str | None:
    """"9.5.1" from a gradle-wrapper.properties naming gradle-9.5.1-bin.zip."""
    match = WRAPPER_DISTRIBUTION.search(text)
    return match.group(2) if match else None


def read_wrapper_gradle_version(paths: ModPaths) -> str | None:
    """The Gradle version the mod builds with, from its wrapper.

    None without a wrapper, or with a distributionUrl this cannot read: the
    caller then applies no Gradle constraint rather than guessing one.
    """
    try:
        text = paths.gradle_wrapper.read_text(encoding="utf-8")
    except OSError:
        return None
    return wrapper_gradle_version(text)


def with_wrapper_gradle_version(
    text: str, version: str, checksum: Callable[[str], str] | None = None
) -> str:
    """The wrapper properties pointing at `version`, same distribution kind.

    A pinned distributionSha256Sum is replaced by the one Gradle publishes, since
    the old sum would make the wrapper refuse the new download. `checksum` gets
    the distribution file name ("gradle-9.5.1-bin.zip") and is only called then.
    Only the properties move: gradle-wrapper.jar and the gradlew scripts download
    any distribution.
    """
    match = WRAPPER_DISTRIBUTION.search(text)
    if not match:
        raise Failure("gradle-wrapper.properties: cannot read distributionUrl")
    kind = match.group(3)
    text = WRAPPER_DISTRIBUTION.sub(
        lambda m: f"{m.group(1)}{version}{m.group(3)}", text, count=1
    )
    if WRAPPER_CHECKSUM.search(text):
        if checksum is None:
            raise Failure("gradle-wrapper.properties pins a checksum, none was given")
        sum_ = checksum(f"gradle-{version}{kind[:-len('.zip')]}.zip")
        text = WRAPPER_CHECKSUM.sub(lambda _: f"distributionSha256Sum={sum_}", text, count=1)
    return text


def published_checksum(distribution: str) -> str:
    url = f"{GRADLE_DISTRIBUTIONS}/{distribution}.sha256"
    value = http_get(url).strip()
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise Failure(f"unexpected checksum from {url}")
    return value


def wrapper_for(
    paths: ModPaths, version: str, checksum: Callable[[str], str] = published_checksum
) -> str | None:
    """The mod's wrapper properties pointing at `version`. None when they already do.

    Writes nothing, and may fetch the published checksum: call it before the
    update writes its first file, so a network failure leaves the mod as it was
    rather than half updated.
    """
    original = paths.gradle_wrapper.read_text(encoding="utf-8")
    if wrapper_gradle_version(original) == version:
        return None
    return with_wrapper_gradle_version(original, version, checksum)


def gradle_version_key(version: str) -> tuple:
    """Order Gradle versions: "9.7" equals "9.7.0", "9.10.0" follows "9.9.0".

    A pre-release ("9.7.0-rc-1") sorts just below its release, so it does not
    satisfy a plugin that requires 9.7.0.
    """
    base, _, suffix = version.partition("-")
    numbers = []
    for chunk in base.split("."):
        if not chunk.isdigit():
            break
        numbers.append(int(chunk))
    while len(numbers) < 3:
        numbers.append(0)
    return (*numbers, 0 if suffix else 1)


# --------------------------------------------------------------------------
# Reading a failed build
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class RootCause:
    """The innermost exception of a failed Gradle build, and where it was thrown."""

    #: "java.lang.NumberFormatException: For input string: \"3-mojang\""
    exception: str
    #: first frame outside the JDK and the language runtimes, without "at " and
    #: without the module prefix: "net.fabricmc.loom.Foo.bar(Foo.java:72)".
    #: None when the cause prints no frame of its own ("... 12 more" only).
    frame: str | None


#: Frames that say nothing about WHOSE code failed: an Integer.parseInt on top of
#: the stack is the JDK doing what it was asked, the culprit is the caller.
_RUNTIME_FRAMES = ("java.", "javax.", "jdk.", "sun.", "com.sun.", "kotlin.", "groovy.", "org.codehaus.groovy.")
_FRAME = re.compile(r"^\s+at\s+(\S.*)$")


def root_cause(log: str) -> RootCause | None:
    """The root cause of the build failure in a `--stacktrace` Gradle log.

    Gradle prints the failure's exception chain after "* Exception is:"; its last
    "Caused by:" is the innermost exception, the one that actually went wrong.
    Only the LAST "* Exception is:" section is read, so a stack trace logged
    earlier by a test or a plugin warning is never mistaken for the failure.
    Without that section (no --stacktrace, or a log cut short), the last
    "Caused by:" of the whole log is the best available answer.
    """
    lines = log.splitlines()
    start = max(
        (index for index, line in enumerate(lines) if line.strip() == "* Exception is:"),
        default=None,
    )
    scope = range(start + 1 if start is not None else 0, len(lines))

    header = None
    for index in scope:
        if lines[index].startswith("Caused by: "):
            header = index
    if header is None:
        if start is None or start + 1 >= len(lines):
            return None
        header = start + 1

    exception = lines[header].removeprefix("Caused by: ").strip()
    frame = None
    for line in lines[header + 1 :]:
        match = _FRAME.match(line)
        if not match:
            break
        text = match.group(1)
        name = text.split("(", 1)[0]
        if "/" in name:
            # "java.base/java.lang.Integer.parseInt": the module says nothing
            text = text[name.rindex("/") + 1 :]
        if not text.startswith(_RUNTIME_FRAMES):
            frame = text
            break
    return RootCause(exception, frame)


# --------------------------------------------------------------------------
# JSON metadata (fabric.mod.json, the mixin config)
# --------------------------------------------------------------------------
def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise Failure(f"{path} is not valid JSON: {exc}") from exc


def write_json(path: Path, data: dict, dry_run: bool) -> None:
    """Rewrite a JSON file with tab indentation, the Fabric convention."""
    if dry_run:
        return
    original = path.read_text(encoding="utf-8")
    write_preserving_final_newline(
        path, original, json.dumps(data, indent="\t", ensure_ascii=False)
    )
