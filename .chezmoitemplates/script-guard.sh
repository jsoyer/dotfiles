# shellcheck shell=sh
# =============================================================================
# Script guard, sourced (not rendered) by every script in .chezmoiscripts as the
# line right after the shebang:
#
#   . "<sourceDir>/.chezmoitemplates/script-guard.sh" && guard_start '<name>'
#
# where <name> is the script's file name without .tmpl. Plain POSIX sh (bash
# 3.2, dash, busybox): keep this file free of template delimiters, chezmoi
# parses .chezmoitemplates/ as templates.
#
# HARD RULE: a chezmoi script never fails or blocks `chezmoi apply`, `chezmoi
# update` or chezmoi-autoupdate (a non-zero exit aborts the whole apply and the
# later scripts never run). The EXIT trap turns any non-zero exit (`exit N`,
# set -e, set -u) into ONE warning line on stderr and exit 0, so `exit 1` in a
# guarded script means "failed, retry later", never "abort the apply".
#
# Retry: chezmoi records a run_once_/run_onchange_ script that exits 0 as done.
# On failure the rendered script ($0) is therefore copied to the pending dir;
# .chezmoiscripts/99-retry/run_after_retry-failed-scripts reruns it at the end
# of each later apply until it succeeds. Any run of the script (by chezmoi or
# by the retry) first clears its record. Every-apply scripts (run_, run_always_*,
# run_after_, run_before_) are rerun by chezmoi anyway: no record.
#
# Upgrade path: the guard line changes the rendered script, so chezmoi would
# rerun every run_once_/run_onchange_ script once (upgrades, bundles, sudo
# steps) on the apply that brings the guard. guard_start skips the body when
# the script without its guard line already ran successfully (its hash is in
# chezmoi's scriptState, the bucket chezmoi itself keys run_once_ on).
# `chezmoi state delete-bucket --bucket=scriptState` still forces a full rerun.
#
# A guarded script must not set its own EXIT trap: use guard_on_exit '<cmd>'.
# Checked by scripts/test_chezmoi_scripts_nonblocking.py.
# =============================================================================

guard_on_exit() {
    _sg_cleanup="${_sg_cleanup:-}${1}
"
}

_sg_sha256() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum | cut -d ' ' -f 1
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 | cut -d ' ' -f 1
    else
        return 1
    fi
}

_sg_exit() {
    _sg_rc=$?
    trap - EXIT
    set +eu
    if [ -n "${_sg_cleanup:-}" ]; then
        eval "$_sg_cleanup"
    fi
    if [ "$_sg_rc" -ne 0 ]; then
        _sg_note='retried on the next apply'
        case "$_sg_name" in
            run_once_*|run_onchange_*)
                if ! (umask 077 && mkdir -p "$_sg_dir" \
                    && cp "$0" "$_sg_dir/$_sg_name.tmp.$$" \
                    && mv -f "$_sg_dir/$_sg_name.tmp.$$" "$_sg_dir/$_sg_name" \
                    && printf '%s\n' "$PPID" >"$_sg_dir/$_sg_name.apply") 2>/dev/null; then
                    rm -f "$_sg_dir/$_sg_name.tmp.$$" 2>/dev/null
                    _sg_note="NOT recorded for retry (cannot write $_sg_dir)"
                fi
                ;;
        esac
        printf 'Warning: %s failed (exit %s), %s\n' "$_sg_name" "$_sg_rc" "$_sg_note" >&2
    fi
    exit 0
}

# True when this exact script, minus its guard line, already ran successfully.
_sg_ran_before_guard() {
    [ -n "${CHEZMOI_EXECUTABLE:-}" ] && [ -x "$CHEZMOI_EXECUTABLE" ] || return 1
    # Byte-exact copy of $0 without the guard line (awk, not sed: BSD sed
    # would add a final newline the rendered script may not have).
    _sg_nl=0
    [ -n "$(tail -c 1 "$0")" ] || _sg_nl=1
    _sg_hash="$(LC_ALL=C awk -v nl="$_sg_nl" '
        /^\. ".*\/\.chezmoitemplates\/script-guard\.sh" && guard_start / { next }
        { if (n++) printf "\n"; printf "%s", $0 }
        END { if (nl) printf "\n" }' "$0" | _sg_sha256)" \
        && [ -n "$_sg_hash" ] || return 1
    # The running apply holds the state file lock (`chezmoi state get` would
    # time out): read a copy. chezmoi writes the state only between scripts,
    # so the copy is consistent. The state file sits next to the config file.
    if [ -n "${CHEZMOI_CONFIG_FILE:-}" ]; then
        _sg_state="${CHEZMOI_CONFIG_FILE%/*}/chezmoistate.boltdb"
    else
        _sg_state="${XDG_CONFIG_HOME:-${HOME}/.config}/chezmoi/chezmoistate.boltdb"
    fi
    [ -f "$_sg_state" ] || return 1
    _sg_copy="$(mktemp "${TMPDIR:-/tmp}/dotfiles-state.XXXXXX")" || return 1
    _sg_seen=''
    if cp "$_sg_state" "$_sg_copy" 2>/dev/null; then
        _sg_seen="$("$CHEZMOI_EXECUTABLE" state get --persistent-state "$_sg_copy" \
            --bucket=scriptState --key="$_sg_hash" </dev/null 2>/dev/null)"
    fi
    rm -f "$_sg_copy"
    [ -n "$_sg_seen" ]
}

guard_start() {
    _sg_name="$1"
    _sg_dir="${XDG_STATE_HOME:-${HOME}/.local/state}/dotfiles/pending-scripts"
    _sg_cleanup=''
    trap _sg_exit EXIT
    if [ -e "$_sg_dir/$_sg_name" ] || [ -e "$_sg_dir/$_sg_name.apply" ]; then
        rm -f "$_sg_dir/$_sg_name" "$_sg_dir/$_sg_name.apply" 2>/dev/null || true
    fi
    case "$_sg_name" in
        run_once_*|run_onchange_*)
            if [ "${DOTFILES_GUARD_RETRY:-}" != 1 ] && _sg_ran_before_guard; then
                exit 0
            fi
            ;;
    esac
    return 0
}
