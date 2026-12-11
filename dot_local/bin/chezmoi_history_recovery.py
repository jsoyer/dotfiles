"""Safely adopt an explicit upstream history rewrite before chezmoi applies it."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

EPOCH = re.compile(r"[1-9][0-9]{0,8}")
BACKUP_LIFETIME = 14 * 24 * 60 * 60
MAINTENANCE = "Next: run chezmoi git -- status --short --branch and preserve local changes"
# Do not let an invoking Git hook or another checkout redirect repository writes.
REPOSITORY_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_QUARANTINE_PATH", "GIT_PREFIX",
)


class RecoveryError(Exception):
    pass


def private_write(path, text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as handle:
        temp = Path(handle.name)
        handle.write(text)
    try:
        temp.chmod(0o600)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def remove_owned_tree(directory):
    def retry_readonly_file(operation, name, exc_info):
        if os.name == "nt" and operation in (os.unlink, os.remove) and isinstance(exc_info[1], PermissionError):
            path = Path(name)
            mode = path.lstat().st_mode
            # Git for Windows marks packed objects read-only.
            if stat.S_ISREG(mode) and not mode & stat.S_IWRITE:
                path.chmod(mode | stat.S_IWRITE)
                operation(name)
                return
        raise exc_info[1]

    shutil.rmtree(directory, onerror=retry_readonly_file)


class Recovery:
    def __init__(self, source, state, timeout):
        self.source = source.absolute()
        self.stage = self.source.with_name(self.source.name + ".new")
        self.state = state
        self.journal = state / "history-recovery.json"
        self.deadline = time.monotonic() + timeout

    def git(self, *args, cwd=None, check=True, no_filters=False):
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
        for name in REPOSITORY_ENV:
            env.pop(name, None)
        if no_filters:
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            # A caller's Git configuration injection must not activate checkout filters.
            for name in list(env):
                if name == "GIT_CONFIG_PARAMETERS" or name.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
                    del env[name]
            env.pop("GIT_CONFIG_COUNT", None)
            env.pop("GIT_CONFIG", None)
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise RecoveryError("history check timed out")
        command = ["git", "-c", "core.hooksPath=" + os.devnull, *args]
        try:
            result = subprocess.run(command, cwd=cwd or self.source, env=env, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=left)
        except subprocess.TimeoutExpired:
            raise RecoveryError("history check timed out") from None
        if result.returncode:
            if check:
                raise RecoveryError("git " + args[0] + " failed")
            return None
        return result.stdout.decode("utf-8", errors="replace")

    @staticmethod
    def parse_epoch(value):
        if value is None:
            return 0
        value = value.strip()
        if not EPOCH.fullmatch(value):
            raise RecoveryError(".history-epoch must contain one positive integer")
        return int(value)

    def epoch(self, ref, cwd=None):
        return self.parse_epoch(self.git("show", ref + ":.history-epoch", cwd=cwd, check=False))

    def saved_epoch(self):
        try:
            return self.parse_epoch((self.state / "history-epoch").read_text(encoding="ascii"))
        except FileNotFoundError:
            return 0

    def backup_path(self, epoch):
        return self.source.with_name(self.source.name + ".pre-epoch-" + str(epoch))

    def restore_interrupted_swap(self):
        if not self.journal.exists():
            return
        try:
            meta = json.loads(self.journal.read_text(encoding="utf-8"))
            epoch, mode = meta["epoch"], meta["mode"]
            if (meta["source"] != str(self.source) or type(epoch) is not int
                    or not 0 <= epoch < 10**9 or type(mode) is not int or not 0 <= mode <= 0o777):
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise RecoveryError("unrecognized history recovery journal; inspect the source and backup") from None
        backup = self.backup_path(epoch)
        if not self.source.exists():
            if backup.is_symlink() or not (backup / ".git").is_dir():
                raise RecoveryError("checkout missing; inspect the history backup before retrying")
            backup.rename(self.source)
            self.source.chmod(mode)
            (self.source / ".git/chezmoi-history-backup").unlink(missing_ok=True)
        if self.stage.exists():
            if self.stage.is_symlink() or not self.stage.is_dir():
                raise RecoveryError("history staging path is unexpected; inspect it before retrying")
            remove_owned_tree(self.stage)
        self.journal.unlink()

    def prune(self):
        prefix = self.source.name + ".pre-epoch-"
        for candidate in self.source.parent.glob(prefix + "*"):
            suffix = candidate.name[len(prefix):]
            if not (suffix == "0" or EPOCH.fullmatch(suffix)):
                continue
            if candidate.is_symlink() or not candidate.is_dir():
                continue
            git_dir = candidate / ".git"
            marker = git_dir / "chezmoi-history-backup"
            if git_dir.is_symlink() or marker.is_symlink() or not marker.is_file():
                continue
            if (time.time() - marker.stat().st_mtime >= BACKUP_LIFETIME
                    and marker.read_text(encoding="ascii").strip() == suffix):
                remove_owned_tree(candidate)

    def head(self, ref="HEAD", cwd=None, check=True):
        result = self.git("rev-parse", "--verify", ref, cwd=cwd, check=check)
        return result.strip() if result else None

    def require_clean(self, head, anchor, tracking, branch):
        dirty = self.git("status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none")
        if dirty:
            lines = ", ".join(dirty.splitlines()[:8])
            # Logs and the Bash status JSON must never contain a control character or an escape.
            lines = "".join(c if c.isprintable() and c not in '\\"' else "?" for c in lines)[:360]
            raise RecoveryError("local changes: " + lines)
        worktrees = self.source / ".git/worktrees"
        if worktrees.is_dir() and any(worktrees.iterdir()):
            raise RecoveryError("the checkout owns linked worktrees that need review")
        if (head != anchor or self.head() != head or self.head(tracking, check=False) != anchor
                or self.git("symbolic-ref", "--short", "HEAD").strip() != branch
                or (self.source / ".git/index.lock").exists()):
            raise RecoveryError("local commits or a concurrent checkout change need review")

    def swap(self, upstream, tracking, branch, candidate, epoch, current, head, anchor):
        backup = self.backup_path(current)
        if self.stage.exists() or self.stage.is_symlink() or backup.exists() or backup.is_symlink():
            raise RecoveryError("staging path or history backup already exists; inspect it before retrying")
        mode = stat.S_IMODE(self.source.stat().st_mode) & 0o777
        self.stage.mkdir(mode=0o700)
        try:
            self.git("clone", "--no-local", "--no-checkout", "--template=", "--branch", branch, "--single-branch",
                     "--", upstream, str(self.stage), cwd=self.source.parent)
            self.git("fetch", "--prune", "--prune-tags", "--force", "origin", cwd=self.stage)
            if (self.head(cwd=self.stage) != candidate or self.head(tracking, cwd=self.stage) != candidate
                    or self.epoch("HEAD", cwd=self.stage) != epoch):
                raise RecoveryError("origin changed during cloning; retry the update")
            self.git("checkout", "--force", branch, cwd=self.stage, no_filters=True)
            self.require_clean(head, anchor, tracking, branch)
            private_write(self.journal, json.dumps({"source": str(self.source), "epoch": current, "mode": mode}))
            marker = self.source / ".git/chezmoi-history-backup"
            private_write(marker, str(current) + "\n")
            self.source.rename(backup)
            try:
                backup.chmod(0o700)
                self.stage.rename(self.source)
            except OSError:
                backup.rename(self.source)
                self.source.chmod(mode)
                marker.unlink(missing_ok=True)
                raise
            self.journal.unlink()
        finally:
            if self.source.is_dir() and self.stage.is_dir():
                remove_owned_tree(self.stage)
        return f"History recovered from epoch {current} to {epoch}"

    @staticmethod
    def pending_ref(branch):
        branch_id = hashlib.sha256(branch.encode("utf-8")).hexdigest()
        return "refs/chezmoi-autoupdate/pending/" + branch_id

    def tracking_branch(self):
        branch = self.git("symbolic-ref", "--short", "HEAD", check=False)
        if branch is None:
            return None
        branch = branch.strip()
        remote = self.git("config", "--get", "branch." + branch + ".remote", check=False)
        merge = self.git("config", "--get", "branch." + branch + ".merge", check=False)
        if not remote or remote.strip() != "origin" or not merge or merge.strip() != "refs/heads/" + branch:
            return None
        return branch

    def prepare(self):
        self.restore_interrupted_swap()
        git_dir = self.source / ".git"
        if self.source.is_symlink() or git_dir.is_symlink() or not git_dir.is_dir():
            return ""
        branch = self.tracking_branch()
        if branch is None:
            return ""
        head = self.head()
        tracking = "refs/remotes/origin/" + branch
        pending = self.pending_ref(branch)
        anchor = self.head(tracking, check=False)
        keep_candidate = False
        try:
            self.git("fetch", "--no-tags", "--no-write-fetch-head", "--refmap=", "origin",
                     "+refs/heads/" + branch + ":" + pending)
            candidate = self.head(pending)
            epoch = self.epoch(pending)
            current = self.epoch("HEAD")
            if epoch <= max(current, self.saved_epoch()):
                if epoch != current:
                    raise RecoveryError("remote history epoch is older than or already recorded by this checkout")
                if anchor and self.git("merge-base", "--is-ancestor", anchor, candidate, check=False) is None:
                    raise RecoveryError("origin rewrote history without increasing .history-epoch")
                keep_candidate = True
                return "fast-forward"
            # The first rollout (missing marker to epoch 1) and linear bumps use ordinary Git updates.
            if self.git("merge-base", "--is-ancestor", head, candidate, check=False) is not None:
                keep_candidate = True
                return "fast-forward"
        finally:
            if not keep_candidate and time.monotonic() < self.deadline:
                self.git("update-ref", "-d", pending, check=False)
        self.require_clean(head, anchor, tracking, branch)
        upstream = self.git("remote", "get-url", "origin").strip()
        return self.swap(upstream, tracking, branch, candidate, epoch, current, head, anchor)

    def advance(self):
        branch = self.tracking_branch()
        if branch is None:
            raise RecoveryError("upstream changed after the history check")
        pending = self.pending_ref(branch)
        candidate = self.head(pending)
        tracking = "refs/remotes/origin/" + branch
        before = self.head(tracking, check=False)
        try:
            # Merge only the commit the preflight checked. Another fetch could race
            # with a force-push and overwrite the old tracking ref on a failed pull.
            self.git("merge", "--ff-only", "--no-edit", candidate)
            # Phase A may have pushed an already newer commit. Keep its tracking ref.
            if before is None or self.git("merge-base", "--is-ancestor", before, candidate, check=False) is not None:
                self.git("update-ref", tracking, candidate, before or "")
        finally:
            if time.monotonic() < self.deadline:
                self.git("update-ref", "-d", pending, candidate, check=False)

    def record(self):
        if not (self.source / ".git").is_dir():
            return
        epoch = self.epoch("HEAD")
        if epoch > 0:
            private_write(self.state / "history-epoch", str(epoch) + "\n")
            self.prune()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "advance", "record"))
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args(argv)
    recovery = Recovery(args.source, args.state, args.timeout)
    try:
        if args.action == "prepare":
            result = recovery.prepare()
            if result:
                print(result)
        elif args.action == "advance":
            recovery.advance()
        else:
            recovery.record()
    except (OSError, UnicodeError, subprocess.SubprocessError, RecoveryError) as error:
        # Operating system and Git error bodies can include private paths or credentials.
        reason = str(error) if isinstance(error, RecoveryError) else type(error).__name__
        print(f"History recovery stopped ({reason}). {MAINTENANCE}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
