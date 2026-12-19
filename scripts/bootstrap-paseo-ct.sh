#!/usr/bin/env bash
#
# bootstrap-paseo-ct.sh — Day-1 bootstrap of a Paseo container (Proxmox LXC,
# Debian or Ubuntu), run as the admin user created by `pct-bootstrap`.
# Idempotent, resumable, never interactive. Writes machine_profile
# `debian-server` on Debian and `ubuntu-server` on Ubuntu.
#
#   curl -fsSL https://raw.githubusercontent.com/jsoyer/dotfiles/<ref>/scripts/bootstrap-paseo-ct.sh \
#     | bash -s -- --flavor claude
#
# Options:
#   --flavor NAME      agent CLI: claude codex copilot grok pi omp agy muse
#                      opencode cline gemini vibe (required)
#   --ref REF          tag | sha | branch of the dotfiles repo (default main,
#                      NOT pinned: pin a tag or a sha for curl | bash)
#   --repo OWNER/NAME  dotfiles repo (default jsoyer/dotfiles)
#   --connect-url URL  1Password Connect URL (default https://satanas.tail79ff1.ts.net:8443)
#   --ts-tag TAG       Tailscale tag the node must carry (default tag:paseo-ct)
#   --no-tailscale     do not install / join Tailscale
#   --ts-authkey-stdin read the Tailscale auth key from the first stdin line
#                      (needs a real pipe: not with `curl | bash`; use the env var then)
#   --yes              accepted for orchestrators; the script never prompts anyway
#   --dry-run          print what would run, change nothing
#   --check            print the state and the result line, change nothing
#
# Environment: TS_AUTHKEY (Tailscale auth key; never an argument, never printed).
#
# Steps: prereq, tailscale, op, chezmoi, config, init, apply, agent-host, password,
# paseo, timer, alerts (non-fatal). Logs go to stderr; stdout carries ONE final line:
#   BOOTSTRAP_RESULT status=ok|failed step=<name> flavor=<f> host=<h> tailscale=<up|login-needed|skipped> op=<ok|missing> alerts=<ok|pending> tag=<ok|pending|failed|skipped> pw=<ok|pending>
#   tag: the node carries the Tailscale tag tag:paseo-ct (ok); an already-joined node gets it
#   with `tailscale set --advertise-tags` when this build lists it (never `up`, never a new login;
#   recent builds do not: use the admin console, Edit ACL tags); pending = not applied
#   yet (log in / ACL not saved / no such flag), failed = refused (tag not in tagOwners?), skipped = --no-tailscale.
#   pw=pending: ~/.paseo/config.json holds no daemon password (CLI not found, helper failed): paseo-setup
#   will not start the service; run 'paseo daemon set-password' as the admin user (status stays ok).
#   alerts=pending: no ~/.config/agent-alert.conf yet (the 1Password Connect token is
#   enrolled AFTER bootstrap), so /etc/agent-alert.conf (read by paseo-health) is not
#   installed; after connect-enroll run: dotfiles-generated-config alert && agent-alert --install-system
# Exit codes: 0 ok, 2 bad usage, 3 prerequisite missing (root, sudo, apt,
# /dev/net/tun), 4 a step failed. Re-running resumes: every step is idempotent.
#
set -euo pipefail

# `pct exec ... sudo -u <admin>` starts in /root, unreadable by a non-root admin
# user, and chezmoi stats ".": always run from the home directory.
cd "${HOME:-/}" 2>/dev/null || cd /

REPO="jsoyer/dotfiles"; REF="main"; FLAVOR=""
CONNECT_URL="https://satanas.tail79ff1.ts.net:8443"
WITH_TAILSCALE=1; DRY_RUN=0; CHECK=0; KEY_STDIN=0
STEP="usage"; TS_STATE="skipped"; HELP=0; ALERTS="pending"; TAG_STATE="skipped"; TS_TAG="tag:paseo-ct"
OS_RELEASE="${BOOTSTRAP_OS_RELEASE:-/etc/os-release}"
TUN_PATH="${BOOTSTRAP_TUN_PATH:-/dev/net/tun}"
PW_DIR="${BOOTSTRAP_PASEO_PW_DIR:-/etc/paseo}"
PW_STATE="none"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/bootstrap-paseo-ct"
SRC_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/chezmoi"
KEYFILE=""
FLAVORS="claude codex copilot grok pi omp agy muse opencode cline gemini vibe"

log()  { printf '[bootstrap-paseo-ct] %s\n' "$*" >&2; }
warn() { printf '[bootstrap-paseo-ct] WARNING: %s\n' "$*" >&2; }
fail() { local code="$1"; shift; printf '[bootstrap-paseo-ct] ERROR: %s\n' "$*" >&2; exit "$code"; }
usage() { sed -n '2,/^set -euo/p' "$0" | sed 's/^# \{0,1\}//; $d' >&2; }
have() { command -v "$1" >/dev/null 2>&1; }
run() {
  if (( DRY_RUN )); then printf '  + %s\n' "$*" >&2; return 0; fi
  "$@" </dev/null
}

mark() { (( DRY_RUN )) || { mkdir -p "$STATE_DIR"; : > "$STATE_DIR/$1.done"; }; }
pw_result() { if grep -qs '"password"' "$HOME/.paseo/config.json" 2>/dev/null; then echo ok; else echo pending; fi; }
op_state() { if have op; then echo ok; else echo missing; fi; }

# One machine-readable line on stdout, always last. Unexpected failures are
# normalised to exit 4.
finish() {
  local rc=$?
  [[ -z "$KEYFILE" ]] || rm -f -- "$KEYFILE"
  unset TS_AUTHKEY
  (( HELP )) && exit "$rc"
  case "$rc" in 0|2|3|4) ;; *) rc=4 ;; esac
  local status=ok; (( rc == 0 )) || status=failed
  printf 'BOOTSTRAP_RESULT status=%s step=%s flavor=%s host=%s tailscale=%s op=%s alerts=%s tag=%s pw=%s\n' \
    "$status" "$STEP" "${FLAVOR:-none}" "$(hostname 2>/dev/null || echo unknown)" "$TS_STATE" "$(op_state)" "$ALERTS" "$TAG_STATE" "$(pw_result)"
  exit "$rc"
}
trap finish EXIT

while [[ $# -gt 0 ]]; do
  case "$1" in
    --flavor)      [[ $# -ge 2 ]] || fail 2 "--flavor needs a value"; FLAVOR="$2"; shift ;;
    --ref)         [[ $# -ge 2 ]] || fail 2 "--ref needs a value"; REF="$2"; shift ;;
    --repo)        [[ $# -ge 2 ]] || fail 2 "--repo needs a value"; REPO="$2"; shift ;;
    --connect-url) [[ $# -ge 2 ]] || fail 2 "--connect-url needs a value"; CONNECT_URL="$2"; shift ;;
    --ts-tag)      [[ $# -ge 2 ]] || fail 2 "--ts-tag needs a value"; TS_TAG="$2"; shift ;;
    --no-tailscale) WITH_TAILSCALE=0 ;;
    --ts-authkey-stdin) KEY_STDIN=1 ;;
    --yes|-y)      ;;
    --dry-run)     DRY_RUN=1 ;;
    --check)       CHECK=1 ;;
    -h|--help)     HELP=1; usage; exit 0 ;;
    *)             fail 2 "Unknown option: $1 (see --help)" ;;
  esac
  shift
done

[[ -n "$FLAVOR" ]] || fail 2 "--flavor is required (one of: $FLAVORS)"
case " $FLAVORS " in *" $FLAVOR "*) ;; *) fail 2 "invalid flavor '$FLAVOR' (one of: $FLAVORS)" ;; esac
[[ "$TS_TAG" =~ ^tag:[A-Za-z0-9-]+$ ]] || fail 2 "invalid --ts-tag"
[[ "$REPO" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || fail 2 "invalid --repo"
[[ "$REF" =~ ^[A-Za-z0-9._/-]+$ ]] || fail 2 "invalid --ref"
[[ "$CONNECT_URL" =~ ^https://[A-Za-z0-9._:-]+(/[A-Za-z0-9._/-]*)?$ ]] || fail 2 "--connect-url must be an https URL"
if (( KEY_STDIN )); then
  [[ ! -t 0 ]] || fail 2 "--ts-authkey-stdin needs the key on a pipe, not a terminal"
  (( WITH_TAILSCALE )) || fail 2 "--ts-authkey-stdin conflicts with --no-tailscale"
fi

PROVIDER="$FLAVOR"; [[ "$FLAVOR" != agy ]] || PROVIDER="antigravity"
ADMIN="${USER:-$(id -un)}"
BIN="$HOME/.local/bin"
export PATH="$BIN:$PATH"
export DEBIAN_FRONTEND=noninteractive

# --- prerequisites --------------------------------------------------------------
STEP="prereq"
[[ "$REF" != main ]] || warn "ref 'main' is not pinned: use a tag or a sha for curl | bash"
[[ "$(id -u)" -ne 0 ]] || fail 3 "run as the admin user created by pct-bootstrap, not root"
[[ -r "$OS_RELEASE" ]] || fail 3 "cannot read $OS_RELEASE"
# shellcheck disable=SC1090 # os-release path is overridable for tests
OS_ID="$(. "$OS_RELEASE"; echo "${ID:-}")"
case "$OS_ID" in
  ubuntu) PROFILE="ubuntu-server" ;;
  debian) PROFILE="debian-server" ;;
  *) fail 3 "unsupported OS '$OS_ID' (Debian or Ubuntu only)" ;;
esac
have apt-get || fail 3 "apt-get not found (Debian or Ubuntu only)"

ts_up() { have tailscale && tailscale ip -4 >/dev/null 2>&1; }
refresh_ts_state() {
  if (( ! WITH_TAILSCALE )); then TS_STATE=skipped
  elif ts_up; then TS_STATE=up
  else TS_STATE=login-needed; fi
}

# Self section of `tailscale status --json` (before "Peer", which carries other nodes' tags).
ts_self() { tailscale status --json 2>/dev/null | tr -d ' \n\t' | sed -n 's/.*"Self":{//p' | sed 's/"Peer":.*//'; }
ts_running() { [[ "$(tailscale status --json 2>/dev/null | tr -d ' \n\t')" == *'"BackendState":"Running"'* ]]; }
ts_has_tag() { [[ "$(ts_self)" == *"\"$TS_TAG\""* ]]; }
retag_cmd() { echo "sudo tailscale set --advertise-tags=$TS_TAG"; }
# `tailscale set` has no --advertise-tags on recent builds (only `up` does): upgrading does not add it.
console_hint() { echo "in the Tailscale admin console: Machines, this node's '...' menu, Edit ACL tags, choose $TS_TAG"; }

# Put an already-joined node under $TS_TAG. `tailscale set` only: nothing else is reset,
# no login, no key in argv. Always non-fatal: sets TAG_STATE=ok|pending|failed.
ensure_tag() {
  if ! ts_running; then TAG_STATE=pending; warn "tailscale is not Running yet: tag $TS_TAG not checked"; return 0; fi
  if ts_has_tag; then TAG_STATE=ok; log "tailscale: node already tagged $TS_TAG"; return 0; fi
  if (( DRY_RUN )); then echo "  + $(retag_cmd)" >&2; TAG_STATE=pending; return 0; fi
  local help rc=0
  help="$(tailscale set --help 2>&1 || true)"
  if [[ "$help" != *advertise-tags* ]]; then
    TAG_STATE=pending
    warn "this tailscale has no 'set --advertise-tags': tag the node $(console_hint), then re-run"
    return 0
  fi
  log "tailscale: node is not tagged $TS_TAG, running: $(retag_cmd)"
  sudo -n tailscale set --advertise-tags="$TS_TAG" </dev/null >/dev/null 2>&1 || rc=$?
  if (( rc != 0 )); then
    TAG_STATE=failed
    warn "tailscale set --advertise-tags failed (exit $rc). Likely cause: $TS_TAG is not in tagOwners, or the ACL is not saved yet. Nothing was broken; fix the ACL and re-run, or tag the node $(console_hint)."
    return 0
  fi
  for _ in 1 2 3 4 5; do
    ts_has_tag && { TAG_STATE=ok; log "tailscale: tag $TS_TAG applied"; return 0; }
    sleep 1 2>/dev/null || true
  done
  TAG_STATE=pending
  warn "tag $TS_TAG requested but not yet applied: the ACL (tagOwners) may not be saved yet; re-run to verify. Nothing was broken."
}

# Tailscale is critical: let it update itself. Only when this build lists the flag; never fatal.
ensure_autoupdate() {
  if (( DRY_RUN )); then echo "  + sudo tailscale set --auto-update" >&2; return 0; fi
  have tailscale || return 0
  local help rc=0
  help="$(tailscale set --help 2>&1 || true)"
  if [[ "$help" != *--auto-update* ]]; then log "tailscale: this build has no 'set --auto-update', left as is"; return 0; fi
  sudo -n tailscale set --auto-update </dev/null >/dev/null 2>&1 || rc=$?
  if (( rc != 0 )); then warn "tailscale set --auto-update failed (exit $rc); not fatal, enable it by hand"; return 0; fi
  log "tailscale: auto-update enabled"
}

# Daemon password without a human. `paseo daemon set-password` only reads a terminal, so a
# small python3 helper (stdlib pty) answers its two prompts. The daemon stores a bcrypt HASH in
# config.json; the plaintext never enters an environment or an argv. A root-only copy
# (/etc/paseo/daemon.password, 0600, no unit reads it) exists ONLY so that
# `paseo-ct-new --store-password` can put it in 1Password; --purge-password-copy deletes it.
# Never rotated; resumable (copy present but no hash yet: the hash is set from the copy).
# Non-fatal: paseo-setup then waits for a manual `paseo daemon set-password`.
read -r -d '' PW_HELPER <<'PY' || true
import fcntl, os, pty, select, signal, struct, sys, termios, time
pw = sys.stdin.readline().rstrip("\n")
paseo, home = sys.argv[1], sys.argv[2]
if not pw:
    sys.exit(2)
pid, fd = pty.fork()
if pid == 0:
    try:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        os.execv(paseo, [paseo, "daemon", "set-password", "--home", home])
    except Exception:
        pass
    os._exit(127)
sent, since, deadline = 0, b"", time.time() + 90
while time.time() < deadline:
    ready, _, _ = select.select([fd], [], [], 0.5)
    if ready:
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        since += data
        continue
    low = since.lower()
    if sent == 0 and b"password" in low:
        pass
    elif sent == 1 and (b"\xe2\x97\x86" in since or b"confirm" in low):
        pass
    else:
        continue
    os.write(fd, pw.encode() + b"\r")
    sent, since = sent + 1, b""
else:
    os.kill(pid, signal.SIGTERM)
    sys.exit(1)
_, status = os.waitpid(pid, 0)
sys.exit(0 if sent >= 1 and os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0 else 1)
PY

# The sudo-started script has the minimal system PATH: on a fresh container the CLI is only
# reachable through mise (shims, or the node install's own bin), so look there explicitly.
MISE_SHIMS="$HOME/.local/share/mise/shims"
# First executable of: PATH, mise shim, ~/.local/bin, ~/.npm-global, newest mise node install.
find_tool() {
  local name="$1" c best="" p
  p="$(command -v "$name" 2>/dev/null || true)"
  if [[ -n "$p" && -x "$p" ]]; then printf '%s' "$p"; return 0; fi
  for c in "$MISE_SHIMS/$name" "$HOME/.local/bin/$name" "$HOME/.npm-global/bin/$name"; do
    if [[ -x "$c" ]]; then printf '%s' "$c"; return 0; fi
  done
  for c in "$HOME"/.local/share/mise/installs/node/*/bin/"$name"; do
    if [[ -x "$c" && ( -z "$best" || "$c" -nt "$best" ) ]]; then best="$c"; fi
  done
  if [[ -n "$best" ]]; then printf '%s' "$best"; fi
  return 0
}

find_paseo() {
  local p npm prefix
  p="$(find_tool paseo)"
  if [[ -z "$p" ]]; then
    npm="$(find_tool npm)"
    if [[ -n "$npm" ]]; then
      prefix="$({ PATH="$MISE_SHIMS:$PATH" "$npm" prefix -g 2>/dev/null || true; } | tail -1)"
      if [[ -n "$prefix" && -x "$prefix/bin/paseo" ]]; then p="$prefix/bin/paseo"; fi
    fi
  fi
  if [[ -n "$p" ]]; then printf '%s' "$p"; fi
  return 0
}

ensure_password() {
  local copy="$PW_DIR/daemon.password" cfg="$HOME/.paseo/config.json" pw="" paseo="" rc=0
  local hint="run 'paseo daemon set-password' by hand"
  if grep -qs '"password"' "$cfg" 2>/dev/null; then log "paseo already has a password (config.json): left as is"; return 0; fi
  if (( DRY_RUN )); then echo "  + generate the daemon password, set it through a pty (python3), root-only copy $copy (0600)" >&2; return 0; fi
  have python3 || { warn "python3 is missing: $hint"; return 0; }
  paseo="$(find_paseo)"
  [[ -n "$paseo" ]] || { warn "paseo CLI not found: $hint"; return 0; }
  if sudo -n grep -qs . "$copy" 2>/dev/null; then
    pw="$(sudo -n head -1 "$copy" 2>/dev/null || true)"
    log "daemon password copy found in $copy: setting the hash from it"
  else
    pw="$(head -c 48 /dev/urandom | base64 | tr -d '\n' || true)"
    if [[ ${#pw} -lt 40 ]]; then warn "could not generate the daemon password: $hint"; return 0; fi
    printf '%s\n' "$pw" | sudo -n sh -c \
      'umask 077; [ -d "$1" ] || { mkdir -p "$1" && chmod 0755 "$1"; }; cat > "$2.tmp" && chmod 0600 "$2.tmp" && mv -f "$2.tmp" "$2"' \
      _ "$PW_DIR" "$copy" || rc=$?
    if (( rc != 0 )) || ! sudo -n grep -qs . "$copy" 2>/dev/null; then pw=""; warn "could not store the root-only password copy: $hint"; return 0; fi
  fi
  PW_STATE="copy"
  printf '%s\n' "$pw" | PATH="$MISE_SHIMS:$PATH" python3 -c "$PW_HELPER" "$paseo" "$HOME/.paseo" >/dev/null 2>&1 || rc=$?
  pw=""
  if (( rc != 0 )) || ! grep -qs '"password"' "$cfg" 2>/dev/null; then
    warn "could not set the daemon password through a terminal (exit $rc): $hint (a copy stays in $copy)"; return 0
  fi
  log "daemon password set (hash in config.json; plaintext only in $copy, not shown)"
}

if (( CHECK )); then
  refresh_ts_state
  [[ ! -f "$STATE_DIR/alerts.done" ]] || ALERTS=ok
  missing=""
  note() { [[ -n "$missing" ]] || missing="$1"; log "missing: $1"; }
  have curl && have git && have gpg || note prereq
  (( ! WITH_TAILSCALE )) || ts_up || note tailscale
  have op || note op
  have chezmoi || note chezmoi
  [[ -f "$HOME/.config/chezmoi/chezmoi.toml" ]] || note config
  [[ -d "$SRC_DIR" ]] || note init
  [[ -x "$BIN/agent-host-setup" && -x "$BIN/paseo-setup" ]] || note apply
  for s in agent-host paseo timer; do [[ -f "$STATE_DIR/$s.done" ]] || note "$s"; done
  [[ -z "$missing" ]] || { STEP="$missing"; exit 4; }
  STEP="check"; exit 0
fi

sudo -n true 2>/dev/null || fail 3 "passwordless sudo is required (pct-bootstrap sets it up)"

if (( WITH_TAILSCALE )) && ! ts_up && [[ ! -e "$TUN_PATH" ]]; then
  STEP="tailscale"
  {
    echo "$TUN_PATH is missing: Tailscale needs the TUN device in the container."
    echo "On the Proxmox host, add to /etc/pve/lxc/<ctid>.conf, then restart the CT:"
    echo "  lxc.cgroup2.devices.allow: c 10:200 rwm"
    echo "  lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file"
  } >&2
  exit 3
fi

# --- 1. apt prerequisites -------------------------------------------------------
STEP="prereq"
log "1/7 apt prerequisites"
run sudo -n apt-get update -qq
run sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl git ca-certificates gnupg sudo python3

# --- 2. Tailscale ---------------------------------------------------------------
STEP="tailscale"
if (( KEY_STDIN )); then IFS= read -r TS_AUTHKEY || true; fi
if (( ! WITH_TAILSCALE )); then
  log "2/7 tailscale: skipped (--no-tailscale)"
else
  if ! have tailscale; then
    log "2/7 installing Tailscale (official installer)"
    if (( DRY_RUN )); then echo "  + curl -fsSL https://tailscale.com/install.sh | sh" >&2
    else curl -fsSL https://tailscale.com/install.sh | sh; fi
  fi
  if ts_up; then
    log "tailscale already joined"
  elif (( DRY_RUN )); then
    echo "  + sudo tailscale up (auth key from the environment/stdin: not shown)" >&2
  elif [[ -n "${TS_AUTHKEY:-}" ]]; then
    rc=0
    ts_help="$(tailscale up --help 2>&1 || true)"   # not a pipe into grep -q: SIGPIPE race under pipefail
    if [[ "$ts_help" == *'file:'* ]]; then
      KEYFILE="$(umask 077; mktemp)"
      printf '%s' "$TS_AUTHKEY" > "$KEYFILE"
      sudo -n tailscale up --auth-key="file:$KEYFILE" </dev/null >/dev/null || rc=$?
      rm -f -- "$KEYFILE"; KEYFILE=""
    else
      # Never put the key in argv (visible in `ps`): refuse instead.
      unset TS_AUTHKEY
      fail 3 "this tailscale has no --auth-key=file: support: upgrade it (re-run after 'sudo tailscale update' or the official installer), or run 'sudo tailscale up' by hand"
    fi
    unset TS_AUTHKEY
    (( rc == 0 )) || fail 4 "tailscale up failed (exit $rc); check the auth key"
  else
    out="$(sudo -n tailscale up --timeout=20s </dev/null 2>&1)" || true
    url="$(printf '%s\n' "$out" | grep -Eo 'https://[^ ]+' | head -1 || true)"
    log "no TS_AUTHKEY: open this URL to log the container in: ${url:-<run 'sudo tailscale up'>}"
    warn "a browser login creates a user-owned UNTAGGED node (not isolated by the ACL): after logging in, re-run this script, it will retag the node with $TS_TAG"
  fi
  unset TS_AUTHKEY
  ensure_autoupdate
  (( DRY_RUN )) || refresh_ts_state
  if ts_up; then ensure_tag; else TAG_STATE=pending; fi
fi

# --- 3. 1Password CLI -----------------------------------------------------------
STEP="op"
if have op; then
  log "3/7 op already installed"
else
  log "3/7 installing the 1Password CLI (apt repo)"
  arch="$(dpkg --print-architecture)"
  if (( DRY_RUN )); then echo "  + 1password apt repo + apt-get install 1password-cli" >&2
  else
    curl -fsSL https://downloads.1password.com/linux/keys/1password.asc \
      | sudo -n gpg --dearmor --yes --output /usr/share/keyrings/1password-archive-keyring.gpg
    echo "deb [arch=$arch signed-by=/usr/share/keyrings/1password-archive-keyring.gpg] https://downloads.1password.com/linux/debian/$arch stable main" \
      | sudo -n tee /etc/apt/sources.list.d/1password.list >/dev/null
    sudo -n apt-get update -qq
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq 1password-cli
  fi
fi

# --- 4. chezmoi + seed config ---------------------------------------------------
STEP="chezmoi"
if have chezmoi; then log "4/7 chezmoi already installed"
else
  log "4/7 installing chezmoi into $BIN"
  if (( DRY_RUN )); then echo "  + curl -fsLS https://get.chezmoi.io | sh -s -- -b $BIN" >&2
  else mkdir -p "$BIN"; curl -fsLS https://get.chezmoi.io | sh -s -- -b "$BIN"; fi
fi

STEP="config"
CFG="$HOME/.config/chezmoi/chezmoi.toml"
if [[ -f "$CFG" ]]; then
  log "chezmoi.toml exists: left untouched"
elif (( DRY_RUN )); then
  echo "  + write $CFG (every key the template would prompt for)" >&2
else
  mkdir -p "$(dirname "$CFG")"
  tmp="$(mktemp "$CFG.XXXXXX")"
  # Every key .chezmoi.toml.tmpl would prompt for, so `init --no-tty` never blocks.
  cat > "$tmp" <<EOF
[data]
    machine_profile = "$PROFILE"
    package_profile = "base"
    op_backend = "connect"
    op_connect_host = "$CONNECT_URL"
    op_service_account = false
    fleet_controller = false
    pi_minimal = false
    install_ocx = false
    install_mas = false
    install_docker = false
    reuse_host_packages = false
    livesync_enable = false
    paseo_flavor = "$FLAVOR"
EOF
  mv -f "$tmp" "$CFG"
fi

# --- 5. init (no apply) + selective apply ---------------------------------------
STEP="init"
log "5/7 chezmoi init (no full apply) at ref $REF"
sha_like=0; [[ "$REF" =~ ^[0-9a-f]{7,40}$ ]] && sha_like=1
if [[ -d "$SRC_DIR/.git" ]]; then
  run git -C "$SRC_DIR" fetch --depth 1 origin "$REF"
  run git -C "$SRC_DIR" checkout --force --detach FETCH_HEAD
elif (( sha_like )); then
  run git clone --depth 1 "https://github.com/$REPO.git" "$SRC_DIR"
  run git -C "$SRC_DIR" fetch --depth 1 origin "$REF"
  run git -C "$SRC_DIR" checkout --force --detach FETCH_HEAD
else
  run git clone --depth 1 --branch "$REF" "https://github.com/$REPO.git" "$SRC_DIR"
fi
run chezmoi init --no-tty

STEP="apply"
# Verified in a sandbox HOME: a targeted apply writes only these 10 files and
# runs no run_* script. Parent directories must be listed (non-recursive) or
# chezmoi refuses a target whose parent does not exist.
TARGETS=()
for d in .local .local/bin .local/share .local/share/agent-host .config .config/secret-read; do
  TARGETS+=("$HOME/$d")
done
for f in .local/bin/secret-read .local/bin/agent-host-setup .local/bin/paseo-setup \
         .local/bin/paseo-version .local/bin/agents-update .local/bin/agent-alert \
         .local/bin/install-ai .local/bin/dotfiles-generated-config \
         .config/secret-read/config \
         .local/share/agent-host/mise-agents.toml; do
  TARGETS+=("$HOME/$f")
done
log "selective chezmoi apply (10 files)"
run chezmoi apply --no-tty --force --recursive=false "${TARGETS[@]}"

# --- 6. Paseo -------------------------------------------------------------------
STEP="agent-host"
log "6/7 agent-host-setup --paseo --agent $FLAVOR"
run "$BIN/agent-host-setup" --paseo --agent "$FLAVOR"
mark agent-host

STEP="password"
ensure_password

STEP="paseo"
log "paseo-setup --provider $PROVIDER"
run sudo -n "$BIN/paseo-setup" --user "$ADMIN" --provider "$PROVIDER"
mark paseo

STEP="timer"
log "agents-update timer"
run sudo -n "$BIN/agents-update" --install-timer --at 05:00 --user "$ADMIN" --restart-on paseo=paseo.service
mark timer

# Non-fatal: the user conf only exists once the Connect token is enrolled, which
# happens after bootstrap. Until then paseo-health (root) cannot alert.
STEP="alerts"
if [[ -f "$HOME/.config/agent-alert.conf" ]] && run "$BIN/agent-alert" --install-system; then
  ALERTS=ok; mark alerts
else
  warn "root alerts not set up (alerts=pending); after connect-enroll: dotfiles-generated-config alert && agent-alert --install-system"
fi

# --- 7. next steps --------------------------------------------------------------
STEP="done"
refresh_ts_state
{
  echo
  echo "Next steps:"
  [[ "$TS_STATE" != login-needed ]] || echo "  - tailscale: finish the login with 'sudo tailscale up' (or re-run with TS_AUTHKEY)"
  echo "  - from a workstation: connect-enroll <this CT> (it must be in the fleet inventory)"
  [[ "$ALERTS" == ok ]] || echo "  - then, on this CT: dotfiles-generated-config alert && agent-alert --install-system  (root alerts: paseo-health)"
  [[ "$(pw_result)" == ok ]] || echo "  - daemon password NOT set (pw=pending): paseo-setup will not start the service. As $ADMIN on this CT: paseo daemon set-password, then: sudo systemctl start paseo.service paseo-health.timer"
  [[ "$PW_STATE" != copy ]] || echo "  - daemon password: hashed in ~/.paseo/config.json, plaintext copy in $PW_DIR/daemon.password (root only); keep it in 1Password from an admin workstation: paseo-ct-new <this CT> --flavor $FLAVOR --store-password --purge-password-copy"
  echo "  - log the agent in on this CT ($FLAVOR), then register it on the dispatcher"
} >&2
exit 0
