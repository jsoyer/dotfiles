#!/usr/bin/env python3
"""Match package-report/1 reports against the manifests of dot_private/.

Never writes to dot_private/ or to package-machines.json; the only outputs are the
two editable TSV tables (hosts.tsv, manifests.tsv) and ingested report files.

  ingest --paste FILE|- [--paste ...] --out DIR
      Extract the first package-report/1 object from pasted terminal text, validate
      it (an `installed` list is refused) and write DIR/<hostname>.json (0600).
  map --reports DIR_OR_FILE... --table-dir DIR [--source .] [--fleet fleet.yml]
      Cross reports (fleet runs and pastes) with dot_private/ and write hosts.tsv
      and manifests.tsv. Existing rows are merged: a `validated=yes` row whose
      computed columns did not change is kept byte for byte, otherwise it goes back
      to `validated=no` with note `changé: <columns>`. Re-running changes nothing.
  check --table-dir DIR [--require-validated] [--source .] [--fleet fleet.yml]
      Validate columns and vocabularies, that every manifest appears once, and that
      the tables hold no tailnet name, 100.x address, `@`, bot token or chat id.
      Exit 1 on any problem (and, with --require-validated, on any `no` row).

  expect --host H --table-dir DIR [--source .]
      JSON {manager: [files]} the validated usage of H (hosts.tsv) makes it read.
  verify --reports DIR_OR_FILE... --table-dir DIR [--source .] [--fleet fleet.yml]
      One line `OK <host>` or `FAIL <host> <reason>[,<reason>]` per host to migrate
      (source fleet|manual, usage not exclude); exit 1 on any FAIL. A missing-report row whose
      note carries `forced-no-report` (decision D31) prints `WAIVED <host> forced-no-report`.
  diff-installed BEFORE.json AFTER.json
      Two `report --json --installed` captures of one host: `manager: identity` per
      identity lost (exit 1), additions only counted on stderr; exit 2 when the
      captures cannot be compared. These three commands never write anything.

Reports come from `fleet packages` (run dirs ~/.local/state/fleet/packages/<UTC>/<alias>.json)
and from Taildrop (~/.local/state/fleet/packages/taildrop/<hostname>.json, pushed by Macs,
Windows PCs and agent-less hosts, see lib/package_taildrop.py), so
`--reports ~/.local/state/fleet/packages/*` now includes the Taildrop reports; the newest of
both wins per host (Taildrop files rank by their mtime).

Library: classify_manifests(source, reports) -> list of row dicts (class, read_by,
lines, unique_entries, proposed_action, note). `reports` may be empty: the machine
registry alone is then the only reader.

Python 3.9, stdlib only.
"""

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "dot_local/bin"))
import _fleet_compat as inventory  # noqa: E402
import _fleet_compat as schema  # noqa: E402
import package_layers as layers  # noqa: E402

HOST_COLUMNS = (
    "hostname",
    "fleet_alias",
    "source",
    "machine_profile",
    "current_profile",
    "proposed_usage",
    "validated",
    "note",
)
MANIFEST_COLUMNS = (
    "file",
    "class",
    "read_by",
    "lines",
    "unique_entries",
    "proposed_action",
    "validated",
    "note",
)
SOURCES = ("fleet", "manual", "missing-report", "no-chezmoi")
# Explicit PRD exception (decision D31): a host migrated before its first report.
# Only a note carrying this token on a missing-report row with a real usage waives
# the report gate in `verify`; the waiver lapses as soon as the row has a report.
FORCED_NOTE = "forced-no-report"
USAGES = ("base", "personal", "professional", "server", "exclude", "")
CLASSES = ("machine", "layer", "legacy", "control", "orphan")
ACTIONS = ("keep", "allowlist", "delete")
EXPECTED_KINDS = (
    "chezmoi-linux",
    "chezmoi-macos",
    "omv",
    "pikvm",
    "guardian",
    "proxmox",
    "windows",
)
NO_CHEZMOI_KINDS = ("homeassistant", "opnsense")
SERVER_PREFIXES = ("omv-", "ha-", "bbh-", "opnsense")
LAYER_KEYS = ("base", "personal", "professional", "server")
TAILDROP_DIR = "taildrop"  # ~/.local/state/fleet/packages/taildrop, filled by package_taildrop.py
FLEET_DIR_STAMP = re.compile(r"(\d{8}T\d{6}Z)(?:-(\d+))?")
SAFE_FILE = re.compile(r"[A-Za-z0-9-]{1,63}")
DECIDE = "à décider"
SECRET_PATTERNS = (
    ("tailnet name (*.ts.net)", re.compile(r"\.ts\.net\b")),
    (
        "tailnet IP (100.x.y.z)",
        re.compile(r"(?<![\d.])100\.\d{1,3}\.\d{1,3}\.\d{1,3}(?![\d.])"),
    ),
    ("'@' sign", re.compile(r"@")),
    ("bot token", re.compile(r"[0-9]{6,}:[A-Za-z0-9_-]{30,}")),
    ("chat id", re.compile(r"-100[0-9]{6,}")),
)


class RolloutError(Exception):
    pass


class UsageError(RolloutError):
    """Inputs that cannot be compared (exit 2)."""


class RefusedPath(RolloutError):
    """A destination that must never be written (exit 2)."""


MIN_ALIAS_LEN = 3


# ------------------------------------------------------------------ helpers


def atomic_write(path, content, mode=0o644):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, str(path))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def refuse_inside(path, private):
    """Raise RefusedPath when `path` is at or under the dot_private directory."""
    resolved, protected = Path(path).resolve(), Path(private).resolve()
    if resolved == protected or protected in resolved.parents:
        raise RefusedPath(
            "refusing to write inside %s (dot_private is never written)" % protected
        )


def read_catalog(source):
    try:
        return layers.read_json(Path(source) / "dot_private/package-layers.json")
    except layers.LayerError as error:
        raise RolloutError(str(error))


def read_registry(source):
    path = Path(source) / "dot_private/package-machines.json"
    if not path.is_file():
        return {}
    try:
        data = layers.read_json(path)
    except layers.LayerError as error:
        raise RolloutError(str(error))
    machines = data.get("machines") if isinstance(data, dict) else None
    return machines if isinstance(machines, dict) else {}


def load_fleet(path):
    try:
        return inventory.load_inventory(str(path))["hosts"]
    except inventory.InventoryError as error:
        raise RolloutError(str(error))


def manager_of(name, catalog):
    if name == "Scoopfile.json":
        return "scoop"
    prefixes = sorted(catalog["host_prefixes"].items(), key=lambda kv: -len(kv[1]))
    for manager, prefix in prefixes:
        if name.startswith(prefix):
            return manager
    return None


def is_control(name, catalog):
    return (
        name in catalog.get("reserved_files", [])
        or name == "Brewfile.tmpl"
        or name.startswith("Brewfile_cu_skip_")
        or (name.startswith("PackageExcludes_") and name.endswith(".json"))
    )


def manifest_names(source, catalog=None):
    """Every control file and manifest in dot_private/, sorted."""
    catalog = catalog or read_catalog(source)
    directory = Path(source) / "dot_private"
    names = []
    for path in directory.iterdir():
        if path.is_file() and (
            is_control(path.name, catalog) or manager_of(path.name, catalog)
        ):
            names.append(path.name)
    return sorted(names)


def catalog_references(catalog):
    layer_files, legacy_files = set(), set()
    for profile in catalog["profiles"].values():
        for config in profile["managers"].values():
            for key, files in config.items():
                (layer_files if key in LAYER_KEYS else legacy_files).update(files)
    for key in ("legacy_brew_host_prefixes", "legacy_brew_flags"):
        for files in catalog.get(key, {}).values():
            legacy_files.update(files)
    return layer_files, legacy_files


# ------------------------------------------------------------------ reports


def validate_report(obj):
    """Validate with the fleet schema (same rules as `fleet packages`)."""
    if isinstance(obj, dict) and isinstance(obj.get("package_report"), dict):
        obj = obj["package_report"]
    if isinstance(obj, dict) and "installed" in obj:
        raise RolloutError("a report carrying `installed` is never accepted")
    try:
        return schema._package_report(obj)  # noqa: SLF001 - the one shared validator
    except schema._Invalid as error:  # noqa: SLF001
        raise RolloutError(str(error))
    except (KeyError, TypeError, ValueError) as error:
        raise RolloutError("malformed package report: %r" % (error,))


def _is_report_object(obj):
    if not isinstance(obj, dict):
        return False
    if isinstance(obj.get("package_report"), dict):
        obj = obj["package_report"]
    return obj.get("schema") == schema.PACKAGE_REPORT_SCHEMA


def extract_report(text):
    """First JSON object of a terminal paste that declares a package-report schema."""
    decoder = json.JSONDecoder()
    index = text.find("{")
    while index != -1:
        try:
            obj, _ = decoder.raw_decode(text, index)
        except ValueError:
            obj = None
        if _is_report_object(obj):
            return obj
        index = text.find("{", index + 1)
    raise RolloutError(
        "no %s object found in the pasted text" % schema.PACKAGE_REPORT_SCHEMA
    )


def report_identity(report):
    return report.get("fleet_alias") or report["hostname"]


# ------------------------------------------------------------ classification


def _registry_readers(source, registry, name_to_identity):
    """-> (readers {file: set(identity)}, machine_files set)."""
    readers, machine = {}, set()
    for key, entry in registry.items():
        if not isinstance(entry, dict):
            continue
        try:
            context = layers.Context(
                source,
                entry.get("machine_profile", ""),
                entry.get("package_profile", ""),
                key,
                target_kind=entry.get("target_kind"),
            )
        except (layers.LayerError, KeyError, TypeError):
            continue
        identity = name_to_identity.get(key.casefold(), key)
        for manager in context.managers:
            try:
                selection = context.selection(manager)
            except layers.LayerError:
                continue
            for name in selection["files"]:
                readers.setdefault(name, set()).add(identity)
            if selection["host"] in selection["files"]:
                machine.add(selection["host"])
    return readers, machine


def _entries(source, name, manager):
    try:
        return set(layers.parse_entries(Path(source) / "dot_private" / name, manager))
    except (layers.LayerError, OSError, ValueError):
        return None


def classify_manifests(source, reports, excluded=(), missing_hosts=()):
    """Classify every manifest of dot_private/ (see the module docstring)."""
    source = Path(source)
    catalog = read_catalog(source)
    layer_files, legacy_files = catalog_references(catalog)
    excluded_keys = {str(x).casefold() for x in excluded}
    active, name_to_identity = [], {}
    for report in reports:
        identity = report_identity(report)
        if {identity.casefold(), report["hostname"].casefold()} & excluded_keys:
            continue
        active.append((identity, report))
        name_to_identity[report["hostname"].casefold()] = identity
        if report.get("fleet_alias"):
            name_to_identity[report["fleet_alias"].casefold()] = identity
    readers, machine_files = _registry_readers(
        source, read_registry(source), name_to_identity
    )
    for identity, report in active:
        for info in report["managers"].values():
            for name in info["files"]:
                readers.setdefault(name, set()).add(identity)
            if info["layers"]["machine"]:
                machine_files.add(info["layers"]["machine"])

    names = manifest_names(source, catalog)
    parsed = {}
    for name in names:
        manager = manager_of(name, catalog)
        if manager and not is_control(name, catalog):
            parsed[name] = _entries(source, name, manager)
    missing = [_missing_entry(m) for m in missing_hosts]
    rows = []
    for name in names:
        manager = manager_of(name, catalog)
        read_by = sorted(readers.get(name, ()), key=lambda s: (s.casefold(), s))
        if is_control(name, catalog):
            klass = "control"
        elif name in machine_files:
            klass = "machine"
        elif name in layer_files:
            klass = "layer"
        elif name in legacy_files:
            klass = "legacy"
        elif read_by:
            # Read by an active host but named by no catalog key: a host overlay
            # reported by a legacy report (layers.machine is null there).
            klass = "machine"
        else:
            klass = "orphan"
        note = ""
        action = {"legacy": "allowlist", "orphan": "delete"}.get(klass, "keep")
        if klass == "orphan":
            near = [label for label, names in missing if _near(names, name)]
            if near:
                action, note = (
                    "keep",
                    "nom proche d'un hôte sans rapport: " + ", ".join(near),
                )
            if read_by:
                action = "keep"
        unique = None
        if klass != "control":
            own = parsed.get(name)
            if own is None:
                note = (note + "; " if note else "") + "illisible"
            else:
                others = set()
                for other, entries in parsed.items():
                    if (
                        other != name
                        and other in readers
                        and entries
                        and manager_of(other, catalog) == manager
                    ):
                        others |= entries
                unique = len(own - others)
        try:
            lines = len(
                (Path(source) / "dot_private" / name)
                .read_text(encoding="utf-8")
                .splitlines()
            )
        except (OSError, UnicodeDecodeError):
            lines = 0
        rows.append(
            {
                "file": name,
                "class": klass,
                "read_by": read_by,
                "lines": lines,
                "unique_entries": unique,
                "proposed_action": action,
                "note": note,
                "manager": manager,
            }
        )
    return rows


def _short(name):
    try:
        return layers.short_hostname(name)
    except layers.LayerError:
        return name


def _missing_entry(item):
    """A missing host is `alias` or `(alias, other name, ...)` -> (label, names)."""
    names = [str(item)] if isinstance(item, str) else [str(n) for n in item if n]
    return names[0], names


def _near(names, file_name):
    """True when a short host name appears in `file_name` on a token boundary."""
    target = file_name.casefold()
    for name in names:
        short = _short(name).casefold()
        if len(short) < MIN_ALIAS_LEN:
            continue
        pattern = r"(?:^|_)" + re.escape(short) + r"(?=$|[_.\-])"
        if re.search(pattern, target):
            return True
    return False


# ------------------------------------------------------------------- hosts


def propose_usage(names, kind=None, machine_profile=None):
    lowered = [n.casefold() for n in names if n]
    for name in lowered:
        if name.startswith(SERVER_PREFIXES) or name.startswith("pikvm"):
            return "server"
    if kind in ("guardian", "proxmox"):
        return "server"
    profile = machine_profile or ""
    if profile.endswith("-server"):
        return "server"
    if profile == "mac-personal":
        return "personal"
    if profile == "mac-pro":
        return "professional"
    if profile == "windows" or kind == "windows":
        return "personal"
    if profile == "rpi":
        return "server"
    return ""


def _stamp_key(directory_name):
    match = FLEET_DIR_STAMP.fullmatch(directory_name)
    if not match:
        return ("", 0)
    return (match.group(1), int(match.group(2) or 1))


def _resolve(report, path, fleet):
    """-> (alias, source, note). See the module docstring / Agent Notes for the rule."""
    stem, hostname = path.stem, report["hostname"]
    aliases = {alias.casefold(): alias for alias in fleet}
    tailnet = {str(h.get("tailnet_name", "")).casefold(): a for a, h in fleet.items()}
    in_run = FLEET_DIR_STAMP.fullmatch(path.parent.name) is not None
    if stem in fleet:
        alias, source = stem, ("fleet" if in_run else "manual")
    else:
        alias = (
            aliases.get(hostname.casefold()) or tailnet.get(hostname.casefold()) or ""
        )
        source = "manual"
    note = ""
    if alias and hostname.casefold() != alias.casefold():
        note = "hostname %s != alias %s" % (hostname, alias)
        known = {str(fleet[alias].get("tailnet_name", "")).casefold()}
        if stem in fleet and not in_run and hostname.casefold() not in known:
            note = "stem != hostname"
    return alias, source, note


def collect_reports(inputs, fleet, err):
    """Parse every report found; keep the most recent one per host identity."""
    candidates = []
    for item in inputs:
        item = Path(item)
        paths = [item] if item.is_file() else sorted(item.rglob("*.json"))
        for path in paths:
            try:
                report = validate_report(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, RolloutError) as error:
                err.write("package_rollout: skipped %s: %s\n" % (path, error))
                continue
            alias, source, note = _resolve(report, path, fleet)
            report = dict(report, fleet_alias=alias)
            mtime = path.stat().st_mtime
            stamp = _stamp_key(path.parent.name)
            if path.parent.name == TAILDROP_DIR:
                # Taildrop reports have no run stamp: rank them by the time they arrived.
                stamp = (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(mtime)), 1)
            key = (stamp, mtime)
            candidates.append(
                {
                    "identity": alias or report["hostname"],
                    "report": report,
                    "path": path,
                    "source": source,
                    "note": note,
                    "key": key,
                }
            )
    chosen = {}
    for candidate in candidates:
        ident = candidate["identity"].casefold()
        if ident not in chosen or candidate["key"] > chosen[ident]["key"]:
            chosen[ident] = candidate
    result = [chosen[k] for k in sorted(chosen)]
    for candidate in result:
        err.write(
            "package_rollout: %s <- %s\n" % (candidate["identity"], candidate["path"])
        )
    return result


def _registry_entry(registry, *names):
    folded = {k.casefold(): v for k, v in registry.items() if isinstance(v, dict)}
    for name in names:
        if name and name.casefold() in folded:
            return folded[name.casefold()]
    return {}


def build_hosts(chosen, fleet, registry):
    rows, seen = [], set()
    for candidate in chosen:
        report = candidate["report"]
        alias = report["fleet_alias"]
        seen.add(candidate["identity"].casefold())
        entry = _registry_entry(registry, report["hostname"], alias)
        profile = report.get("machine_profile") or entry.get("machine_profile") or ""
        current = (
            "legacy"
            if report["legacy"]
            else (report.get("package_profile") or entry.get("package_profile") or "")
        )
        kind = fleet.get(alias, {}).get("kind") if alias else None
        usage = propose_usage([alias, report["hostname"]], kind, profile)
        rows.append(
            {
                "hostname": report["hostname"],
                "fleet_alias": alias,
                "source": candidate["source"],
                "machine_profile": profile,
                "current_profile": current,
                "proposed_usage": usage,
                "validated": "no",
                "note": _join(candidate["note"], "" if usage else DECIDE),
            }
        )
    for alias in sorted(fleet):
        host = fleet[alias]
        if alias.casefold() in seen:
            continue
        kind = host.get("kind")
        if kind in NO_CHEZMOI_KINDS or inventory.has_no_chezmoi(host):
            # no chezmoi, so no package layer: never waited for (tag no-chezmoi in fleet.yml)
            source, hint = "no-chezmoi", ""
        elif kind in EXPECTED_KINDS:
            source = "missing-report"
            hint = (
                "fleet packages"
                if host.get("ssh_user")
                else "pas d'agent: coller package-plan report --json"
            )
        else:
            continue
        entry = _registry_entry(registry, alias, host.get("tailnet_name"))
        profile = entry.get("machine_profile", "")
        usage = propose_usage([alias], kind, profile)
        rows.append(
            {
                "hostname": alias,
                "fleet_alias": alias,
                "source": source,
                "machine_profile": profile,
                "current_profile": entry.get("package_profile", ""),
                "proposed_usage": usage,
                "validated": "no",
                "note": _join(hint, "" if usage else DECIDE),
            }
        )
    return sorted(rows, key=_host_key)


def _join(*parts):
    return "; ".join(p for p in parts if p)


def _host_key(row):
    return ((row["fleet_alias"] or row["hostname"]).casefold(), row["hostname"])


# ------------------------------------------------------------ tables / merge


def _clean(value):
    return re.sub(r"[\t\r\n]+", " ", str(value)).strip()


def render_table(columns, rows):
    lines = ["\t".join(columns)]
    for row in rows:
        lines.append("\t".join(_clean(row[c]) for c in columns))
    return "\n".join(lines) + "\n"


def read_table(path, columns):
    path = Path(path)
    if not path.is_file():
        return []
    lines = [x.rstrip("\r") for x in path.read_text(encoding="utf-8").split("\n")]
    if not lines or tuple(lines[0].split("\t")) != tuple(columns):
        raise RolloutError("%s: unexpected header" % path)
    rows = []
    for number, line in enumerate(lines[1:], 2):
        if not line.strip():
            continue
        cells = line.split("\t")
        if len(cells) != len(columns):
            raise RolloutError(
                "%s:%d: expected %d columns" % (path, number, len(columns))
            )
        rows.append(dict(zip(columns, cells)))
    return rows


def merge_rows(computed, existing, key, computed_cols, editable, recompute=()):
    """Merge freshly computed rows with the user's table (see module docstring)."""
    old = {key(row): row for row in existing}
    merged = []
    for row in computed:
        previous = old.get(key(row))
        if previous is None:
            merged.append(row)
            continue
        changed = [c for c in computed_cols if previous.get(c, "") != row[c]]
        if previous.get("validated") == "yes" and not changed:
            merged.append(previous)
            continue
        result = dict(row)
        for column in editable:
            kept = previous.get(column, "")
            auto_note = column == "note" and kept == DECIDE
            if kept and not auto_note and not (changed and column in recompute):
                result[column] = kept
        if previous.get("validated") == "yes":
            result["validated"] = "no"
            result["note"] = "changé: " + ",".join(changed)
        merged.append(result)
    return merged


def manifest_rows(rows):
    return [
        {
            "file": r["file"],
            "class": r["class"],
            "read_by": ",".join(r["read_by"]),
            "lines": str(r["lines"]),
            "unique_entries": ""
            if r["unique_entries"] is None
            else str(r["unique_entries"]),
            "proposed_action": r["proposed_action"],
            "validated": "no",
            "note": r["note"],
        }
        for r in rows
    ]


def _missing_names(row, fleet, registry):
    """Alias first, then every other name the host may carry in file names."""
    alias = row["fleet_alias"] or row["hostname"]
    host = fleet.get(alias, {})
    names = [alias, host.get("tailnet_name"), host.get("hostname")]
    wanted = {str(n).casefold() for n in names if n}
    names += [
        key
        for key, entry in registry.items()
        if isinstance(entry, dict) and key.casefold() in wanted
    ]
    return tuple(dict.fromkeys(str(n) for n in names if n))


def _report_dropped(label, old, new, key, err):
    kept = {key(row) for row in new}
    for row in old:
        if key(row) not in kept:
            err.write(
                "package_rollout: %s: dropped row %s (validated=%s)\n"
                % (label, key(row), row.get("validated", ""))
            )


def cmd_map(args, out, err):
    source = Path(args.source)
    table_dir = Path(args.table_dir)
    refuse_inside(table_dir, source / "dot_private")
    fleet = load_fleet(args.fleet or inventory.default_file())
    registry = read_registry(source)
    old_hosts = read_table(table_dir / "hosts.tsv", HOST_COLUMNS)
    old_manifests = read_table(table_dir / "manifests.tsv", MANIFEST_COLUMNS)
    chosen = collect_reports(args.reports, fleet, err)
    host_rows = build_hosts(chosen, fleet, registry)
    host_key = lambda r: (r["fleet_alias"] or r["hostname"]).casefold()  # noqa: E731
    hosts = merge_rows(
        host_rows,
        old_hosts,
        host_key,
        ("machine_profile", "current_profile", "source"),
        ("proposed_usage", "note"),
    )
    excluded = [host_key(r) for r in hosts if r["proposed_usage"] == "exclude"]
    missing = [
        _missing_names(r, fleet, registry)
        for r in hosts
        if r["source"] == "missing-report" and r["proposed_usage"] != "exclude"
    ]
    classified = classify_manifests(
        source,
        [c["report"] for c in chosen],
        excluded=excluded,
        missing_hosts=missing,
    )
    manifests = merge_rows(
        manifest_rows(classified),
        old_manifests,
        lambda r: r["file"],
        ("class", "read_by"),
        ("proposed_action", "note"),
        recompute=("proposed_action", "note"),
    )
    manifests.sort(key=lambda r: r["file"])
    hosts.sort(key=_host_key)
    _report_dropped("hosts.tsv", old_hosts, hosts, host_key, err)
    _report_dropped("manifests.tsv", old_manifests, manifests, lambda r: r["file"], err)
    atomic_write(table_dir / "hosts.tsv", render_table(HOST_COLUMNS, hosts))
    atomic_write(table_dir / "manifests.tsv", render_table(MANIFEST_COLUMNS, manifests))
    out.write(
        "hosts.tsv: %d rows, manifests.tsv: %d rows\n" % (len(hosts), len(manifests))
    )
    return 0


# ------------------------------------------------------------------- check


def _scan_secrets(label, text, problems):
    for number, line in enumerate(text.splitlines(), 1):
        for what, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                problems.append("%s:%d: forbidden %s" % (label, number, what))


def _read_checked(path, columns, problems):
    if not path.is_file():
        problems.append("%s: missing" % path.name)
        return []
    text = path.read_text(encoding="utf-8")
    _scan_secrets(path.name, text, problems)
    try:
        return read_table(path, columns)
    except RolloutError as error:
        problems.append(str(error))
        return []


def check_tables(table_dir, source, fleet, require_validated=False):
    table_dir, problems = Path(table_dir), []
    hosts = _read_checked(table_dir / "hosts.tsv", HOST_COLUMNS, problems)
    manifests = _read_checked(table_dir / "manifests.tsv", MANIFEST_COLUMNS, problems)
    seen = set()
    for row in hosts:
        ident = (row["fleet_alias"] or row["hostname"]).casefold()
        label = "hosts.tsv:" + (row["fleet_alias"] or row["hostname"] or "?")
        if not row["hostname"]:
            problems.append(label + ": empty hostname")
        if ident in seen:
            problems.append(label + ": duplicated host")
        seen.add(ident)
        if row["source"] not in SOURCES:
            problems.append(label + ": invalid source")
        if row["proposed_usage"] not in USAGES:
            problems.append(label + ": invalid proposed_usage")
        if row["validated"] not in ("yes", "no"):
            problems.append(label + ": validated must be yes or no")
        if FORCED_NOTE in row["note"] and not (
            row["source"] == "missing-report"
            and row["proposed_usage"] not in ("", "exclude")
        ):
            problems.append(
                label
                + ": %s needs source missing-report and a real proposed_usage"
                % FORCED_NOTE
            )
        host = fleet.get(row["fleet_alias"])
        if (
            row["proposed_usage"] == "base"
            and host
            and host.get("ssh_user")
            and "base-ok" not in row["note"]
        ):
            problems.append(
                label + ": usage base on a fleet host needs 'base-ok' in note"
            )
    expected = manifest_names(source)
    listed = [row["file"] for row in manifests]
    for name in expected:
        if listed.count(name) != 1:
            problems.append(
                "manifests.tsv:%s: expected exactly once, found %d"
                % (name, listed.count(name))
            )
    for name in sorted(set(listed) - set(expected)):
        problems.append("manifests.tsv:%s: not a manifest of dot_private/" % name)
    for row in manifests:
        label = "manifests.tsv:" + row["file"]
        if row["class"] not in CLASSES:
            problems.append(label + ": invalid class")
        if row["proposed_action"] not in ACTIONS:
            problems.append(label + ": invalid proposed_action")
        if row["validated"] not in ("yes", "no"):
            problems.append(label + ": validated must be yes or no")
        if not row["lines"].isdigit():
            problems.append(label + ": lines must be a number")
        if row["unique_entries"] and not row["unique_entries"].isdigit():
            problems.append(label + ": unique_entries must be a number or empty")
    if require_validated:
        pending = [
            ("hosts.tsv", r["fleet_alias"] or r["hostname"])
            for r in hosts
            if r["validated"] != "yes"
        ]
        pending += [
            ("manifests.tsv", r["file"]) for r in manifests if r["validated"] != "yes"
        ]
        if pending:
            problems.append(
                "%d row(s) not validated, first: %s:%s" % (len(pending), *pending[0])
            )
    return problems


def cmd_check(args, out, err):
    source = Path(args.source)
    fleet = load_fleet(args.fleet or inventory.default_file())
    problems = check_tables(args.table_dir, source, fleet, args.require_validated)
    for problem in problems:
        err.write("package_rollout: %s\n" % problem)
    if problems:
        return 1
    out.write("ok\n")
    return 0


# ------------------------------------------------------------------ ingest


def cmd_ingest(args, out, err):
    destination = Path(args.out)
    refuse_inside(destination, ROOT / "dot_private")
    for paste in args.paste:
        text = (
            sys.stdin.read()
            if paste == "-"
            else Path(paste).read_text(encoding="utf-8", errors="replace")
        )
        report = validate_report(extract_report(text))
        hostname = report["hostname"]
        if not SAFE_FILE.fullmatch(hostname):
            raise RolloutError("unsafe hostname %r" % hostname)
        target = destination / (hostname + ".json")
        if target.parent != destination:
            raise RolloutError("unsafe report path")
        atomic_write(
            target, json.dumps(report, indent=2, sort_keys=True) + "\n", mode=0o600
        )
        out.write("%s\n" % target)
    return 0


# ------------------------------------------------- expect / verify / diff-installed


def _host_key_of(row):
    return (row["fleet_alias"] or row["hostname"]).casefold()


def expected_files(source, row, registry, fallback_profile=None, hostname=None):
    """-> {manager: [files]} the manifests the validated usage of `row` makes a host read."""
    label = row["fleet_alias"] or row["hostname"]
    if row["validated"] != "yes":
        raise RolloutError("%s: row not validated" % label)
    usage = row["proposed_usage"]
    if usage in ("", "exclude"):
        raise RolloutError("%s: no usage to expect (%r)" % (label, usage))
    entry = _registry_entry(registry, row["hostname"], row["fleet_alias"])
    profile = row["machine_profile"] or entry.get("machine_profile") or fallback_profile
    if not profile:
        raise RolloutError("%s: unknown machine_profile" % label)
    try:
        context = layers.Context(
            source,
            profile,
            usage,
            hostname or row["hostname"],
            target_kind=entry.get("target_kind"),
        )
        return {
            manager: list(context.selection(manager)["files"])
            for manager in context.managers
        }
    except (layers.LayerError, KeyError, TypeError) as error:
        raise RolloutError("%s: %s" % (label, error))


def _host_rows(table_dir):
    path = Path(table_dir) / "hosts.tsv"
    if not path.is_file():
        raise RolloutError("%s: missing" % path)
    return read_table(path, HOST_COLUMNS)


def cmd_expect(args, out, err):
    source = Path(args.source)
    wanted = args.host.casefold()
    rows = [
        r
        for r in _host_rows(args.table_dir)
        if wanted in (r["hostname"].casefold(), r["fleet_alias"].casefold())
    ]
    if not rows:
        raise RolloutError("%s: not in hosts.tsv" % args.host)
    files = expected_files(source, rows[0], read_registry(source))
    out.write(json.dumps(files, indent=2, sort_keys=True) + "\n")
    return 0


# Details of `expect-failed` reasons, printed to stderr (the reason token stays fixed).
_LAST_DETAIL = []


def _verify_host(row, candidate, source, registry):
    """-> list of failure reasons (empty = OK) for one host to verify."""
    if row["validated"] != "yes":
        return ["not-validated"]
    if candidate is None:
        return ["missing-report"]
    report, reasons = candidate["report"], []
    profile = report.get("package_profile")
    if report.get("legacy") or profile == "legacy":
        reasons.append("legacy")
    elif profile != row["proposed_usage"]:
        reasons.append("profile-mismatch")
    if not report.get("registered"):
        reasons.append("unregistered-report")
    if report.get("source_branch") != "main":
        reasons.append("wrong-branch")
    managers = report.get("managers")
    if not isinstance(managers, dict):
        reasons.append("files-differ")
        return reasons
    try:
        # Same hostname source as `expect`: the hosts.tsv row (the machine overlay
        # file is named after it), never the report's own hostname.
        expected = expected_files(
            source, row, registry, fallback_profile=report.get("machine_profile")
        )
    except RolloutError as error:
        reasons.append("expect-failed")
        _LAST_DETAIL.append(str(error))
    else:
        actual = {
            name: info.get("files") if isinstance(info, dict) else None
            for name, info in managers.items()
        }
        if actual != expected:
            reasons.append("files-differ")
    return reasons


def _is_forced(row):
    return (
        FORCED_NOTE in row["note"]
        and row["source"] == "missing-report"
        and row["proposed_usage"] not in ("", "exclude")
    )


def cmd_verify(args, out, err):
    source = Path(args.source)
    fleet = load_fleet(args.fleet or inventory.default_file())
    rows = _host_rows(args.table_dir)
    registry = read_registry(source)
    chosen = {
        c["identity"].casefold(): c for c in collect_reports(args.reports, fleet, err)
    }
    failed, checked = False, set()
    for row in sorted(rows, key=_host_key):
        if _is_forced(row):
            out.write("WAIVED %s %s\n" % (row["fleet_alias"] or row["hostname"], FORCED_NOTE))
            continue
        if row["source"] not in ("fleet", "manual") or row["proposed_usage"] == "exclude":
            continue
        key = _host_key_of(row)
        checked.add(key)
        del _LAST_DETAIL[:]
        reasons = _verify_host(row, chosen.get(key), source, registry)
        label = row["fleet_alias"] or row["hostname"]
        for detail in _LAST_DETAIL:
            err.write("package_rollout: %s: expect-failed: %s\n" % (label, detail))
        if reasons:
            out.write("FAIL %s %s\n" % (label, ",".join(reasons)))
        else:
            out.write("OK %s\n" % label)
        failed = failed or bool(reasons)
    excluded = {_host_key_of(r) for r in rows if r["proposed_usage"] == "exclude"}
    for key, candidate in sorted(chosen.items()):
        if key in checked or key in excluded or candidate["report"]["registered"]:
            continue
        out.write("FAIL %s unregistered-report\n" % candidate["identity"])
        failed = True
    return 1 if failed else 0


def _load_capture(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise UsageError("%s: %s" % (path, error))
    if isinstance(data, dict) and isinstance(data.get("package_report"), dict):
        data = data["package_report"]
    managers = data.get("managers") if isinstance(data, dict) else None
    if (
        not isinstance(data, dict)
        or not isinstance(managers, dict)
        or not isinstance(data.get("hostname"), str)
    ):
        raise UsageError("%s: not a package report" % path)
    captured = {}
    for name, info in managers.items():
        items = info.get("installed") if isinstance(info, dict) else None
        if items is None:
            continue
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            raise UsageError("%s: manager %s: invalid installed list" % (path, name))
        captured[name] = set(items)
    return data["hostname"], captured


def _short_host(name):
    return name.split(".", 1)[0].casefold()


def cmd_diff_installed(args, out, err):
    host_before, before = _load_capture(args.before)
    host_after, after = _load_capture(args.after)
    if not before or not after:
        raise UsageError(
            "a report without `installed` (capture with `package-plan report --json --installed`)"
        )
    if _short_host(host_before) != _short_host(host_after):
        raise UsageError("captures of different hosts: %s, %s" % (host_before, host_after))
    uncaptured = sorted(set(before) - set(after))
    if uncaptured:
        raise UsageError("no `installed` after the migration for: " + ", ".join(uncaptured))
    lost, added = [], 0
    for manager in sorted(before):
        lost += ["%s: %s" % (manager, i) for i in sorted(before[manager] - after[manager])]
        added += len(after[manager] - before[manager])
    for line in lost:
        out.write(line + "\n")
    err.write("package_rollout: %d lost, %d added\n" % (len(lost), added))
    return 1 if lost else 0


# -------------------------------------------------------------------- main


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    ingest = sub.add_parser("ingest", help="validate and store a pasted report")
    ingest.add_argument("--paste", action="append", required=True, metavar="FILE")
    ingest.add_argument("--out", required=True)
    for name in ("map", "check"):
        command = sub.add_parser(name)
        command.add_argument("--table-dir", required=True)
        command.add_argument("--source", default=str(ROOT))
        command.add_argument("--fleet")
        if name == "map":
            command.add_argument("--reports", nargs="+", required=True)
        else:
            command.add_argument("--require-validated", action="store_true")
    expect = sub.add_parser("expect")
    expect.add_argument("--host", required=True)
    expect.add_argument("--table-dir", required=True)
    expect.add_argument("--source", default=str(ROOT))
    verify = sub.add_parser("verify")
    verify.add_argument("--reports", nargs="+", required=True)
    verify.add_argument("--table-dir", required=True)
    verify.add_argument("--source", default=str(ROOT))
    verify.add_argument("--fleet")
    diff = sub.add_parser("diff-installed")
    diff.add_argument("before", metavar="BEFORE.json")
    diff.add_argument("after", metavar="AFTER.json")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    handler = {
        "ingest": cmd_ingest,
        "map": cmd_map,
        "check": cmd_check,
        "expect": cmd_expect,
        "verify": cmd_verify,
        "diff-installed": cmd_diff_installed,
    }[args.command]
    try:
        return handler(args, sys.stdout, sys.stderr)
    except (RolloutError, OSError) as error:
        sys.stderr.write("package_rollout: %s\n" % error)
        return 2 if isinstance(error, (RefusedPath, UsageError)) else 1


if __name__ == "__main__":
    sys.exit(main())
