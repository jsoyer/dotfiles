"""Minimal stdlib-only inventory & package-report/1 schema helpers for package_rollout.py.

Full Fleet lives in jsoyer/homelab/fleet/ (extracted in HLAB-7). Keeping this small
compat shim lets package_rollout.py and package_delivery_watch.py run in dotfiles CI
without requiring a checkout of the private homelab repo.
"""

import os
import re
from typing import Any, Dict, List

PACKAGE_REPORT_SCHEMA = "package-report/1"
SAFE_REPORT_HOSTNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_MANAGER = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SAFE_REPORT_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MAX_MANAGERS = 16
MAX_MANAGER_FILES = 64
MAX_INSTALLED_COUNT = 100000
MAX_REPORT_ERRORS = 32
NO_CHEZMOI_TAG = "no-chezmoi"


class InventoryError(Exception):
    pass


class _Invalid(Exception):
    pass


def _clean_text(text: str, limit: int = 200) -> str:
    cleaned = "".join(ch if (ch >= " " and ch != "\x7f") else " " for ch in text)
    return cleaned[:limit]


def _opt_str(obj: Dict[str, Any], key: str, limit: int = 200) -> str:
    val = obj.get(key)
    if val is None:
        return ""
    if not isinstance(val, str):
        raise _Invalid("%s must be a string" % key)
    return _clean_text(val, limit)


def _req_bool(obj: Dict[str, Any], key: str) -> bool:
    val = obj.get(key)
    if not isinstance(val, bool):
        raise _Invalid("%s must be a boolean" % key)
    return val


def _file_names(val: Any, key: str) -> List[str]:
    if not isinstance(val, list) or len(val) > MAX_MANAGER_FILES:
        raise _Invalid("%s must be a list of file names" % key)
    out: List[str] = []
    for name in val:
        if not isinstance(name, str) or not SAFE_REPORT_FILE.fullmatch(name):
            raise _Invalid("%s holds an invalid file name" % key)
        out.append(name)
    return out


def _layer_names(val: Any, key: str) -> List[str]:
    if not isinstance(val, list) or len(val) > MAX_MANAGER_FILES or not all(isinstance(v, str) for v in val):
        raise _Invalid("%s must be a list of strings" % key)
    return [_clean_text(v, 128) for v in val]


def _manager(name: str, val: Any) -> Dict[str, Any]:
    key = "managers.%s" % name
    if not isinstance(val, dict):
        raise _Invalid("%s must be an object" % key)
    if "installed" in val:
        raise _Invalid("%s: the installed package list is never accepted" % key)
    layers = val.get("layers")
    if not isinstance(layers, dict):
        raise _Invalid("%s.layers must be an object" % key)
    machine = layers.get("machine")
    if machine is not None and not isinstance(machine, str):
        raise _Invalid("%s.layers.machine must be a string or null" % key)
    count = val.get("installed_count")
    if count is not None and (type(count) is not int or not 0 <= count <= MAX_INSTALLED_COUNT):
        raise _Invalid("%s.installed_count invalid" % key)
    host_file = val.get("host_file")
    if not isinstance(host_file, str):
        raise _Invalid("%s.host_file must be a string" % key)
    return {
        "files": _file_names(val.get("files"), key + ".files"),
        "layers": {
            "base": _layer_names(layers.get("base"), key + ".layers.base"),
            "usage": _layer_names(layers.get("usage"), key + ".layers.usage"),
            "machine": _clean_text(machine, 128) if machine is not None else None,
        },
        "host_file": _clean_text(host_file, 200),
        "host_file_exists": _req_bool(val, "host_file_exists"),
        "exclude_file_exists": _req_bool(val, "exclude_file_exists"),
        "installed_count": count,
    }


def _report_errors(val: Any) -> List[Dict[str, str]]:
    if not isinstance(val, list) or len(val) > MAX_REPORT_ERRORS:
        raise _Invalid("errors must be a list")
    out: List[Dict[str, str]] = []
    for item in val:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("manager"), str)
            or not isinstance(item.get("error"), str)
        ):
            raise _Invalid("errors item invalid")
        out.append({"manager": _clean_text(item["manager"], 64), "error": _clean_text(item["error"], 200)})
    return out


def _package_report(obj: Any) -> Dict[str, Any]:
    if not isinstance(obj, dict):
        raise _Invalid("package_report must be an object")
    if obj.get("schema") != PACKAGE_REPORT_SCHEMA:
        raise _Invalid("unsupported package_report schema")
    hostname = obj.get("hostname")
    if not isinstance(hostname, str) or not SAFE_REPORT_HOSTNAME.fullmatch(hostname):
        raise _Invalid("package_report hostname invalid")
    managers = obj.get("managers")
    if not isinstance(managers, dict) or len(managers) > MAX_MANAGERS:
        raise _Invalid("managers must be an object of at most %d entries" % MAX_MANAGERS)
    clean_managers: Dict[str, Any] = {}
    for name, val in managers.items():
        if not isinstance(name, str) or not SAFE_MANAGER.fullmatch(name):
            raise _Invalid("manager name invalid")
        clean_managers[name] = _manager(name, val)
    return {
        "schema": PACKAGE_REPORT_SCHEMA,
        "hostname": hostname,
        "registered": _req_bool(obj, "registered"),
        "machine_profile": _opt_str(obj, "machine_profile", 80),
        "package_profile": _opt_str(obj, "package_profile", 80),
        "legacy": _req_bool(obj, "legacy"),
        "target_kind": _opt_str(obj, "target_kind", 80),
        "os": _opt_str(obj, "os", 80),
        "source_branch": _opt_str(obj, "source_branch", 200),
        "source_commit": _opt_str(obj, "source_commit", 80),
        "managers": clean_managers,
        "errors": _report_errors(obj.get("errors")),
    }


def _strip_comment(text: str) -> str:
    quote = ""
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1].isspace()):
            return text[:i]
    return text


def _parse_scalar(raw: str) -> Any:
    s = raw.strip()
    if s in ("true", "True"):
        return True
    if s in ("false", "False"):
        return False
    if s in ("null", "None", "~", ""):
        return None
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        return [] if not inner else [_parse_scalar(x) for x in inner.split(",")]
    if re.fullmatch(r"-?[0-9]+", s):
        return int(s)
    return s


def load_inventory(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError as exc:
        raise InventoryError("cannot read %s: %s" % (path, exc))

    hosts: Dict[str, Dict[str, Any]] = {}
    in_hosts = False
    cur_alias = ""
    cur_list_key = ""
    for lineno, raw in enumerate(lines, 1):
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()
        if indent == 0:
            in_hosts = content == "hosts:"
            cur_alias = ""
            cur_list_key = ""
            continue
        if not in_hosts:
            continue
        if indent == 2 and content.endswith(":"):
            cur_alias = content[:-1].strip()
            hosts[cur_alias] = {}
            cur_list_key = ""
        elif indent == 4 and cur_alias and ":" in content:
            key, val = content.split(":", 1)
            key = key.strip()
            if val.strip() == "":
                hosts[cur_alias][key] = []
                cur_list_key = key
            else:
                hosts[cur_alias][key] = _parse_scalar(val)
                cur_list_key = ""
        elif indent >= 6 and cur_alias and cur_list_key and content.startswith("- "):
            hosts[cur_alias][cur_list_key].append(_parse_scalar(content[2:]))
        elif indent == 4 and cur_alias and content.startswith("- "):
            if isinstance(hosts[cur_alias].get(cur_list_key), list):
                hosts[cur_alias][cur_list_key].append(_parse_scalar(content[2:]))
    if not hosts:
        raise InventoryError("%s invalid: no hosts found" % path)
    return {"hosts": hosts}


def has_no_chezmoi(host: Dict[str, Any]) -> bool:
    tags = host.get("tags")
    return isinstance(tags, list) and NO_CHEZMOI_TAG in tags


def default_file() -> str:
    base = os.environ.get("FLEET_DIR") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "fleet"
    )
    return os.environ.get("FLEET_YML") or os.path.join(base, "fleet.yml")
