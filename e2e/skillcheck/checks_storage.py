"""Evidence checks over the world saves a pass recorded, against the storage contract of the skills.

The directory registry below is the claim under test: it is copied from the skills repository's
contracts/storage.md section 1 (owner, live, backup, stage, lock, byte limit and extra files per directory).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from evidence import Pass, Result, canonical, check, member, sha256, strict


@dataclass(frozen=True)
class Row:
    directory: str
    live: str
    backup: str | None
    stage: str | None
    lock: str | None
    max_bytes: int
    extras: tuple[str, ...] = ()
    exclusive: bool = False
    staging_layout: bool = False


def flat(directory, extension, max_bytes, extras=(), exclusive=False, base="state"):
    return Row(directory, f"{base}.{extension}", f"{base}.prev.{extension}", f"{base}.next.{extension}", "writer.lock",
               max_bytes, extras, exclusive)


ROWS = {row.directory: row for row in (
    flat("bootstrap/v1", "json", 16_384, (r"state\.legacy-v1\.json", r"state\.legacy-v1\.next\.json")),
    flat("citizens/v1", "json", 65_536, (r"state\.legacy-v1\.json",)),
    flat("jobs/v1", "jsonl", 2_097_152, (r"state\.schema0\.original\.jsonl",)),
    flat("leases/v1", "jsonl", 1_048_576),
    flat("plans/v1", "jsonl", 262_144),
    Row("skills/v1", "manifest.json", "manifest.previous.json", None, ".writer.lock", 65_536, staging_layout=True),
    flat("evidence/v1", "json", 65_536),
    flat("blueprints/v1", "jsonl", 65_536, (r"[0-9a-f]{64}\.body\.json",), base="manifest"),
    flat("accomplishments/v1", "jsonl", 1_048_576, exclusive=True),
    flat("knowledge-access/v1", "jsonl", 1_048_576, exclusive=True),
    flat("organizations/v1", "jsonl", 262_144),
    flat("mandates/v1", "jsonl", 524_288),
    flat("observations", "json", 65_536, (r"state\.legacy-v1\.json",)),
    Row("cache/retrieval/v1", "metadata.bin", None, "metadata.pending.bin", None, 4_194_304),
)}
OUTSIDE = ("diagnostics/primitive/v1",)
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
STAGING_ENTRIES = {"bodies": r"[0-9a-f]{64}\.json", "staging": UUID + r"\.part", "quarantine": r"manifest-" + UUID + r"\.json"}


def data_dirs(view: Pass, directory: str) -> list[Path]:
    return [d for world in view.worlds() for d in [world / "data/cognitivecraft" / directory] if d.is_dir()]


def verdict(view: Pass, checked: list[Path], problems: list[str], what: str) -> Result:
    if not checked:
        return Result("NOT_RUN", f"no recorded save contains {what}")
    if problems:
        return Result("FAIL", "; ".join(problems[:6]) + (f" (+{len(problems) - 6} more)" if len(problems) > 6 else ""),
                      view.rel(checked[0]))
    return Result("PASS", f"{len(checked)} recorded save(s) checked", view.rel(checked[0]))


def where(view: Pass, path: Path) -> str:
    return view.rel(path)


@check("store-dirs")
def store_dirs(view: Pass) -> Result:
    """Every directory under data/cognitivecraft belongs to the registry (or leads to a registered one)."""
    allowed = set()
    for directory in list(ROWS) + list(OUTSIDE):
        parts = directory.split("/")
        allowed.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    allowed.update(f"skills/v1/{name}" for name in STAGING_ENTRIES)
    checked, problems = [], []
    for world in view.worlds():
        base = world / "data/cognitivecraft"
        if not base.is_dir():
            continue
        checked.append(base)
        for path in sorted(p for p in base.rglob("*") if p.is_dir()):
            rel = path.relative_to(base).as_posix()
            if rel not in allowed and not rel.startswith(OUTSIDE):
                problems.append(f"unregistered directory {where(view, path)}")
    return verdict(view, checked, problems, "data/cognitivecraft")


@check("store-files")
def store_files(view: Pass, directory: str) -> Result:
    """Names, entry kinds, lock and byte limits of a store directory (or of `all`) follow the registry row."""
    if directory == "all":
        results = [(d, store_files(view, d)) for d in ROWS]
        failed = [f"{d}: {r.observed}" for d, r in results if r.outcome == "FAIL"]
        ran = [r for _, r in results if r.outcome != "NOT_RUN"]
        if failed:
            return Result("FAIL", "; ".join(failed)[:600], next(r.evidence for _, r in results if r.outcome == "FAIL"))
        if not ran:
            return Result("NOT_RUN", "no recorded save contains a registered store")
        return Result("PASS", f"{len(ran)} of {len(ROWS)} registered directories present and conforming", ran[0].evidence)
    row = ROWS[directory]
    names = {n for n in (row.live, row.backup, row.stage, row.lock) if n}
    checked, problems = data_dirs(view, directory), []
    for folder in checked:
        entries = sorted(folder.iterdir())
        if row.exclusive and len(entries) > 8:
            problems.append(f"{where(view, folder)} has {len(entries)} entries")
        for entry in entries:
            label = where(view, entry)
            if entry.is_symlink():
                problems.append(f"symbolic link {label}")
            elif entry.is_dir():
                pattern = STAGING_ENTRIES.get(entry.name) if row.staging_layout else None
                if pattern is None:
                    problems.append(f"unexpected directory {label}")
                    continue
                for inner in entry.iterdir():
                    if not inner.is_file() or not re.fullmatch(pattern, inner.name):
                        problems.append(f"unexpected entry {where(view, inner)}")
                    elif inner.stat().st_size > row.max_bytes:
                        problems.append(f"{where(view, inner)} exceeds {row.max_bytes} bytes")
            elif entry.name not in names and not any(re.fullmatch(p, entry.name) for p in row.extras):
                problems.append(f"unexpected file {label}")
            elif entry.name != row.lock and entry.stat().st_size > row.max_bytes:
                problems.append(f"{label} has {entry.stat().st_size} bytes, limit {row.max_bytes}")
        if row.lock:
            lock = folder / row.lock
            if not lock.is_file():
                problems.append(f"missing lock {where(view, lock)}")
            elif lock.stat().st_size:
                problems.append(f"lock {where(view, lock)} holds {lock.stat().st_size} bytes")
    return verdict(view, checked, problems, directory)


@check("staging-dirs")
def staging_dirs(view: Pass, directory: str) -> Result:
    checked, problems = data_dirs(view, directory), []
    for folder in checked:
        for name in STAGING_ENTRIES:
            if not (folder / name).is_dir():
                problems.append(f"missing {where(view, folder / name)}")
    return verdict(view, checked, problems, directory)


def companion(path: Path, name: str | None) -> Path | None:
    return path.with_name(name) if name else None


def files_for(view: Pass, rel_file: str) -> list[Path]:
    """The named live file and its backup, in every recorded save."""
    directory, name = rel_file.rsplit("/", 1)
    row = ROWS[directory]
    found = []
    for folder in data_dirs(view, directory):
        for candidate in (folder / name, companion(folder / name, row.backup if name == row.live else None)):
            if candidate is not None and candidate.is_file():
                found.append(candidate)
    return found


def members_problem(value: dict, members: str) -> str | None:
    return None if members == "*" else shape_problem(value, members)


@check("jsonl-envelope")
def jsonl_envelope(view: Pass, directory: str, members: str) -> Result:
    """Header line canonical with exactly these members, sha256 of the payload, canonical records, LF endings."""
    row = ROWS[directory]
    checked, problems = files_for(view, f"{directory}/{row.live}"), []
    for path in checked:
        label, data = where(view, path), path.read_bytes()
        if not data.endswith(b"\n"):
            problems.append(f"{label} does not end with a line feed")
            continue
        head, _, payload = data.partition(b"\n")
        try:
            header = strict(head.decode("utf-8"))
            lines = payload.decode("utf-8").split("\n")[:-1]
            records = [strict(line) for line in lines]
        except ValueError as error:
            problems.append(f"{label} is not strict JSON lines: {error}")
            continue
        if canonical(header).encode() != head:
            problems.append(f"{label} header is not canonical")
        if any(canonical(r) != line for r, line in zip(records, lines)):
            problems.append(f"{label} has a non-canonical record line")
        if problem := members_problem(header, members):
            problems.append(f"{label} header {problem}")
        if header.get("sha256") != sha256(payload):
            problems.append(f"{label} header sha256 does not match its payload")
        if "records" in header and header["records"] != len(records):
            problems.append(f"{label} header records={header['records']} but {len(records)} lines")
    return verdict(view, checked, problems, directory)


def json_object(path: Path) -> tuple[dict | None, str | None]:
    data = path.read_bytes()
    try:
        value = strict(data.decode("utf-8"))
    except ValueError as error:
        return None, f"not strict JSON: {error}"
    if canonical(value).encode() != data:
        return value, "not canonical"
    return value, None


@check("checksum-envelope")
def checksum_envelope(view: Pass, rel_file: str, members: str) -> Result:
    checked, problems = files_for(view, rel_file), []
    for path in checked:
        value, problem = json_object(path)
        label = where(view, path)
        if value is None or problem:
            problems.append(f"{label} {problem}")
            continue
        if problem := members_problem(value, members):
            problems.append(f"{label} {problem}")
        body = {k: v for k, v in value.items() if k != "checksum"}
        if value.get("checksum") != sha256(canonical(body).encode()):
            problems.append(f"{label} checksum does not match its content")
    return verdict(view, checked, problems, rel_file)


@check("canonical-object")
def canonical_object(view: Pass, rel_file: str, members: str) -> Result:
    checked, problems = files_for(view, rel_file), []
    for path in checked:
        value, problem = json_object(path)
        if value is None or problem:
            problems.append(f"{where(view, path)} {problem}")
        elif problem := members_problem(value, members):
            problems.append(f"{where(view, path)} {problem}")
    return verdict(view, checked, problems, rel_file)


def read_member(path: Path, member_path: str):
    data = path.read_bytes()
    if path.suffix == ".jsonl":
        head = strict(data.partition(b"\n")[0].decode("utf-8"))
        return member({"header": head}, member_path)
    return member(strict(data.decode("utf-8")), member_path)


@check("backup-earlier")
def backup_earlier(view: Pass, rel_file: str, member_path: str | None = None) -> Result:
    """Where a backup exists, it is a complete earlier snapshot: its counter is lower than the live one.

    Takes `<file> <member>` or a comma list of `<file>:<member>` pairs."""
    if member_path is None:
        results = [backup_earlier(view, *pair.split(":")) for pair in rel_file.split(",")]
        failed = [r for r in results if r.outcome == "FAIL"]
        ran = [r for r in results if r.outcome == "PASS"]
        if failed:
            return failed[0]
        if not ran:
            return Result("NOT_RUN", "no recorded save holds a live file with its backup")
        return Result("PASS", "; ".join(r.observed for r in ran)[:600], ran[0].evidence)
    directory, name = rel_file.rsplit("/", 1)
    row = ROWS[directory]
    checked, problems, pairs = [], [], []
    for folder in data_dirs(view, directory):
        live, backup = folder / name, folder / str(row.backup)
        if live.is_file() and backup.is_file():
            checked.append(live)
            try:
                old, new = read_member(backup, member_path), read_member(live, member_path)
            except ValueError as error:
                problems.append(f"{where(view, backup)} unreadable: {error}")
                continue
            pairs.append((old, new))
            if not (isinstance(old, int) and isinstance(new, int) and old < new):
                problems.append(f"{where(view, folder)} backup {member_path}={old} live {member_path}={new}")
    result = verdict(view, checked, problems, f"{rel_file} with a backup")
    if result.outcome == "PASS":
        steps = sorted({new - old for old, new in pairs})
        return Result("PASS", f"{len(pairs)} live/backup pair(s); live minus backup in {steps}", result.evidence)
    return result


@check("skill-bodies")
def skill_bodies(view: Pass) -> Result:
    """Each manifest entry's body is bodies/<identity digest>.json, with bodySha256 and bodyBytes of its bytes."""
    checked, problems = data_dirs(view, "skills/v1"), []
    for folder in checked:
        manifest = folder / "manifest.json"
        if not manifest.is_file():
            continue
        for entry in strict(manifest.read_text()).get("entries", []):
            identity = member(entry, "ref.sha256")
            body = folder / "bodies" / f"{identity}.json"
            if not body.is_file():
                problems.append(f"{where(view, manifest)} names missing body {identity}")
            elif sha256(body.read_bytes()) != entry.get("bodySha256"):
                problems.append(f"{where(view, body)} bytes differ from bodySha256")
            elif body.stat().st_size != entry.get("bodyBytes"):
                problems.append(f"{where(view, body)} size differs from bodyBytes")
    return verdict(view, checked, problems, "skills/v1")


@check("archive")
def archive(view: Pass, rel_file: str) -> Result:
    directory, name = rel_file.rsplit("/", 1)
    checked = [f for d in data_dirs(view, directory) for f in [d / name] if f.is_file()]
    problems = []
    for path in checked:
        try:
            json.loads(path.read_text())
        except ValueError as error:
            problems.append(f"{where(view, path)} is not JSON: {error}")
    return verdict(view, checked, problems, rel_file)


def shape_problem(value, members: str) -> str | None:
    """`a,b?,c=2` means exactly a and c, b when present, and c equal to the JSON value 2."""
    names = [n.split("=", 1)[0] for n in members.split(",")]
    expected = dict(n.split("=", 1) for n in members.split(",") if "=" in n)
    required = {n for n in names if not n.endswith("?")}
    allowed = required | {n[:-1] for n in names if n.endswith("?")}
    if not isinstance(value, dict):
        return f"{type(value).__name__} instead of an object"
    if missing := required - set(value):
        return f"missing {sorted(missing)}"
    if extra := set(value) - allowed:
        return f"unexpected {sorted(extra)}"
    for name, text in expected.items():
        if value.get(name) != json.loads(text):
            return f"{name}={json.dumps(value.get(name))} instead of {text}"
    return None


@check("record-members")
def record_members(view: Pass, directory: str, members: str, kind: str | None = None) -> Result:
    """Every record line of a JSON-lines store (or every record with `kind` = <kind>) has exactly these members."""
    row = ROWS[directory]
    checked, problems, counted = files_for(view, f"{directory}/{row.live}"), [], 0
    for path in checked:
        for number, line in enumerate(path.read_text().split("\n")[1:-1], 2):
            record = strict(line)
            if kind is not None and record.get("kind") != kind:
                continue
            counted += 1
            if problem := shape_problem(record, members):
                problems.append(f"{where(view, path)} line {number}: {problem}")
    if checked and not counted:
        return Result("NOT_RUN", f"no record{' of kind ' + kind if kind else ''} in {directory}", where(view, checked[0]))
    result = verdict(view, checked, problems, directory)
    return Result(result.outcome, f"{counted} record(s); " + result.observed, result.evidence) if result.outcome == "PASS" else result


@check("item-members")
def item_members(view: Pass, rel_file: str, member_path: str, members: str) -> Result:
    """Every item of the array at <member_path> of a JSON store file has exactly these members."""
    checked, problems, counted = files_for(view, rel_file), [], 0
    for path in checked:
        items = member(strict(path.read_text()), member_path)
        items = [items] if isinstance(items, dict) else items
        for index, item in enumerate(items or []):
            counted += 1
            if problem := shape_problem(item, members):
                problems.append(f"{where(view, path)} {member_path}[{index}]: {problem}")
    if not counted:
        return Result("NOT_RUN", f"no item at {member_path} in {rel_file}", where(view, checked[0]) if checked else "")
    result = verdict(view, checked, problems, rel_file)
    return Result(result.outcome, f"{counted} item(s); " + result.observed, result.evidence) if result.outcome == "PASS" else result


@check("lease-epochs")
def lease_epochs(view: Pass) -> Result:
    """After a restart, a lease restored from an earlier epoch is never ACTIVE (it was republished INTERRUPTED)."""
    checked, problems, restored = [], [], 0
    for path in files_for(view, "leases/v1/state.jsonl"):
        lines = path.read_text().split("\n")[:-1]
        epoch = strict(lines[0]).get("epoch")
        for record in map(strict, lines[1:]):
            if record.get("epoch") != epoch:
                restored += 1
                if path not in checked:
                    checked.append(path)
                if record.get("state") == "ACTIVE":
                    problems.append(f"{where(view, path)}: lease {record.get('id')} of epoch {record.get('epoch')} is ACTIVE")
    result = verdict(view, checked, problems, "a lease restored after a restart")
    return Result(result.outcome, f"{restored} restored lease record(s); " + result.observed, result.evidence) \
        if result.outcome == "PASS" else result


def jsonl_records(view: Pass, directory: str) -> list[tuple[Path, int, dict]]:
    row = ROWS[directory]
    out = []
    for path in files_for(view, f"{directory}/{row.live}"):
        for number, line in enumerate(path.read_text().split("\n")[1:-1], 2):
            out.append((path, number, strict(line)))
    return out


def counted_verdict(view: Pass, checked: list[Path], problems: list[str], counted: int, what: str) -> Result:
    if not counted:
        return Result("NOT_RUN", f"no {what} in any recorded save", where(view, checked[0]) if checked else "")
    result = verdict(view, checked, problems, what)
    return Result(result.outcome, f"{counted} checked; " + result.observed, result.evidence) \
        if result.outcome == "PASS" else result


@check("kind-values")
def kind_values(view: Pass, directory: str, kind: str, members: str) -> Result:
    """The `value` of every record of this kind has exactly these members."""
    records = jsonl_records(view, directory)
    checked = sorted({path for path, _, _ in records})
    problems, counted = [], 0
    for path, number, record in records:
        if record.get("kind") == kind:
            counted += 1
            if problem := shape_problem(record.get("value"), members):
                problems.append(f"{where(view, path)} line {number}: {problem}")
    return counted_verdict(view, checked, problems, counted, f"{kind} record of {directory}")


@check("record-items")
def record_items(view: Pass, directory: str, array_path: str, members: str) -> Result:
    """Every item of the array at <array_path> of every record that has it has exactly these members."""
    records = jsonl_records(view, directory)
    checked = sorted({path for path, _, _ in records})
    problems, counted = [], 0
    for path, number, record in records:
        for index, item in enumerate(member(record, array_path) or []):
            counted += 1
            if problem := shape_problem(item, members):
                problems.append(f"{where(view, path)} line {number} {array_path}[{index}]: {problem}")
    return counted_verdict(view, checked, problems, counted, f"{array_path} item in {directory}")


@check("body-files")
def body_files(view: Pass, rel_dir: str, members: str) -> Result:
    """Every immutable body file in <rel_dir> is canonical JSON with exactly these root members."""
    checked, problems = [], []
    for world in view.worlds():
        folder = world / "data/cognitivecraft" / rel_dir
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            checked.append(path)
            value, problem = json_object(path)
            if value is None or problem:
                problems.append(f"{where(view, path)} {problem}")
            elif problem := shape_problem(value, members):
                problems.append(f"{where(view, path)} {problem}")
    return verdict(view, checked, problems, f"a body file in {rel_dir}")


ARCHIVES = re.compile(r"state\.legacy-v1(\.next)?\.json|state\.schema0\.original\.jsonl")


@check("canonical-stores")
def canonical_stores(view: Pass) -> Result:
    """Every JSON document a store wrote (live, backup and body files, each JSON-lines line) is canonical text."""
    checked, problems = [], []
    for world in view.worlds():
        base = world / "data/cognitivecraft"
        for directory, row in ROWS.items():
            folder = base / directory
            if not folder.is_dir():
                continue
            for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix in (".json", ".jsonl")):
                if ARCHIVES.fullmatch(path.name) or "quarantine" in path.parts:
                    continue
                checked.append(path)
                text = path.read_text(encoding="utf-8")
                documents = text.split("\n")[:-1] if path.suffix == ".jsonl" else [text]
                for document in documents:
                    try:
                        if canonical(strict(document)) != document:
                            problems.append(f"{where(view, path)} is not canonical text")
                            break
                    except ValueError as error:
                        problems.append(f"{where(view, path)} is outside the value model: {error}")
                        break
    result = verdict(view, checked, problems, "a store file")
    return Result(result.outcome, f"{len(checked)} file(s); " + result.observed, result.evidence) \
        if result.outcome == "PASS" else result


@check("retrieval-cache")
def retrieval_cache(view: Pass) -> Result:
    """metadata.bin starts with magic CCRI and schema 1, names the world of the save and ends with the
    SHA-256 of every byte before the checksum."""
    import struct
    import uuid as uuidlib
    checked, problems = [], []
    for folder in data_dirs(view, "cache/retrieval/v1"):
        path = folder / "metadata.bin"
        if not path.is_file():
            continue
        checked.append(path)
        data, label = path.read_bytes(), where(view, path)
        if len(data) < 24 + 32 or data[:4] != b"CCRI" or struct.unpack(">i", data[4:8])[0] != 1:
            problems.append(f"{label} does not start with magic CCRI and schema 1")
            continue
        if sha256(data[:-32]) != data[-32:].hex():
            problems.append(f"{label} checksum does not match")
        journal = folder.parents[2] / "jobs/v1/state.jsonl"
        if journal.is_file():
            world = strict(journal.read_text().partition("\n")[0]).get("world")
            if str(uuidlib.UUID(bytes=data[8:24])) != world:
                problems.append(f"{label} world differs from the save's world {world}")
    return verdict(view, checked, problems, "cache/retrieval/v1/metadata.bin")


DIAGNOSTIC_FILES = re.compile(r"writer\.lock|salt\.bin|segment-[0-7]\.jsonl|report\.json|report\.json\.tmp")


@check("diagnostics-dir")
def diagnostics_dir(view: Pass) -> Result:
    """diagnostics/primitive/v1 is private (0700 directories, 0600 files), holds only its own names, an empty
    lock and a 32-byte salt."""
    checked, problems = [], []
    for world in view.worlds():
        base = world / "data/cognitivecraft"
        folder = base / "diagnostics/primitive/v1"
        if not folder.is_dir():
            continue
        checked.append(folder)
        for directory in (base / "diagnostics", base / "diagnostics/primitive", folder):
            if directory.is_symlink() or directory.stat().st_mode & 0o777 != 0o700:
                problems.append(f"{where(view, directory)} mode {oct(directory.stat().st_mode & 0o777)}")
        for entry in folder.iterdir():
            if not entry.is_file() or entry.is_symlink() or not DIAGNOSTIC_FILES.fullmatch(entry.name):
                problems.append(f"unexpected entry {where(view, entry)}")
            elif entry.stat().st_mode & 0o777 != 0o600:
                problems.append(f"{where(view, entry)} mode {oct(entry.stat().st_mode & 0o777)}")
        salt, lock = folder / "salt.bin", folder / "writer.lock"
        if not salt.is_file() or salt.stat().st_size != 32:
            problems.append(f"{where(view, salt)} is not 32 bytes")
        if not lock.is_file() or lock.stat().st_size:
            problems.append(f"{where(view, lock)} missing or not empty")
    return verdict(view, checked, problems, "diagnostics/primitive/v1")


@check("blueprint-bodies")
def blueprint_bodies(view: Pass) -> Result:
    """Each <sha256>.body.json is canonical text whose SHA-256 is its name; every manifest record has its body."""
    checked, problems = [], []
    for folder in data_dirs(view, "blueprints/v1"):
        for body in sorted(folder.glob("*.body.json")):
            checked.append(body)
            data = body.read_bytes()
            if sha256(data) != body.name.split(".")[0]:
                problems.append(f"{where(view, body)} bytes do not hash to its name")
            elif json_object(body)[1]:
                problems.append(f"{where(view, body)} is not canonical text")
        manifest = folder / "manifest.jsonl"
        if manifest.is_file():
            for line in manifest.read_text().split("\n")[1:-1]:
                ref = strict(line).get("ref")
                if not (folder / f"{ref}.body.json").is_file():
                    problems.append(f"{where(view, manifest)} names missing body {ref}")
    return verdict(view, checked, problems, "a blueprint body")


LEGACY_MEMBERS = ["schemaVersion", "agents", "skills", "usage", "villageMemory"]


@check("legacy-state")
def legacy_state(view: Pass) -> Result:
    """data/ai-villages/state.json holds its five members in declaration order, printed with two-space
    indentation and no trailing line feed; the write protocol leaves no state.json.tmp behind."""
    checked, problems = [], []
    for world in view.worlds():
        path = world / "data/ai-villages/state.json"
        if not path.is_file():
            continue
        checked.append(path)
        text, label = path.read_text(encoding="utf-8"), where(view, path)
        value = json.loads(text)
        if list(value) != LEGACY_MEMBERS:
            problems.append(f"{label} members {list(value)}")
        if json.dumps(value, indent=2, ensure_ascii=False) != text:
            problems.append(f"{label} is not printed with two-space indentation and no trailing line feed")
        if path.with_name("state.json.tmp").exists():
            problems.append(f"{label}: state.json.tmp left behind")
        backup = path.with_name("state.json.bak")
        if backup.exists():
            try:
                json.loads(backup.read_text(encoding="utf-8"))
            except ValueError:
                problems.append(f"{where(view, backup)} is not JSON")
    return verdict(view, checked, problems, "data/ai-villages/state.json")
