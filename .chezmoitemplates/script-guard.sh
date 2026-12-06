# shellcheck shell=sh
# =============================================================================
# Script guard, sourced (not rendered) by every script in .chezmoiscripts as the
# line right after the shebang:
#
#   [ -r "<g>" ] && . "<g>" && guard_start '<name>'
#
# with <g> = <sourceDir>/.chezmoitemplates/script-guard.sh (an unreadable guard
# leaves the script unguarded instead of failing it: `.` of a missing file
# would abort sh/dash).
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
# Interrupts: INT and TERM keep their status (130, 143) so Ctrl-C still stops
# the apply; the script is recorded for retry like any other failure.
#
# Upgrade path: the guard line changes the rendered script, so chezmoi would
# rerun every run_once_/run_onchange_ script once (upgrades, bundles, sudo
# steps) on the apply that brings the guard. guard_start skips the body when
# the script without its guard line already ran successfully, read where
# chezmoi itself decides: run_once_ in scriptState (key = content hash),
# run_onchange_ in entryState (key = target path, field contentsSHA256).
#
# A guarded script must not set its own EXIT/INT/TERM trap (use guard_on_exit
# '<cmd>') nor `exec` another program (the trap would be lost).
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
    trap - EXIT INT TERM
    set +eu
    # Interrupted during the state lookup: drop its temp copy of the state.
    if [ -n "${_sg_copy:-}" ]; then
        rm -f "$_sg_copy" 2>/dev/null
    fi
    [ -z "${_sg_signal:-}" ] || _sg_rc="$_sg_signal"
    if [ -n "${_sg_cleanup:-}" ]; then
        eval "$_sg_cleanup"
    fi
    if [ "$_sg_rc" -eq 0 ]; then
        rm -f "$_sg_dir/$_sg_name.retry" 2>/dev/null
        exit 0
    fi
    _sg_note='retried on the next apply'
    case "$_sg_name" in
        run_once_*|run_onchange_*)
            if ! (umask 077 && mkdir -p "$_sg_dir" \
                && chmod 700 "${_sg_dir%/*}" "$_sg_dir" \
                && cp "$0" "$_sg_dir/$_sg_name.tmp.$$" \
                && chmod 600 "$_sg_dir/$_sg_name.tmp.$$" \
                && mv -f "$_sg_dir/$_sg_name.tmp.$$" "$_sg_dir/$_sg_name" \
                && printf '%s\n' "$PPID" >"$_sg_dir/$_sg_name.apply") 2>/dev/null; then
                rm -f "$_sg_dir/$_sg_name.tmp.$$" 2>/dev/null
                _sg_note="NOT recorded for retry (cannot write $_sg_dir)"
            fi
            ;;
    esac
    if [ -n "${_sg_signal:-}" ]; then
        # Interrupted: keep the status so the apply stops as the user asked.
        printf 'Warning: %s interrupted (exit %s), %s\n' "$_sg_name" "$_sg_rc" "$_sg_note" >&2
        exit "$_sg_rc"
    fi
    printf 'Warning: %s failed (exit %s), %s\n' "$_sg_name" "$_sg_rc" "$_sg_note" >&2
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
        /^(\[ -r ".*\/\.chezmoitemplates\/script-guard\.sh" \] && )?\. ".*\/\.chezmoitemplates\/script-guard\.sh" && guard_start / { next }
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
        case "$_sg_name" in
            run_once_*)
                _sg_seen="$("$CHEZMOI_EXECUTABLE" state get --persistent-state "$_sg_copy" \
                    --bucket=scriptState --key="$_sg_hash" </dev/null 2>/dev/null)"
                ;;
            *)
                # run_onchange_: the hash chezmoi last ran for this target.
                _sg_target="$(_sg_target_path)" \
                    && _sg_seen="$("$CHEZMOI_EXECUTABLE" state get --persistent-state "$_sg_copy" \
                        --bucket=entryState --key="$_sg_target" </dev/null 2>/dev/null \
                        | grep -F "\"contentsSHA256\": \"$_sg_hash\"")"
                ;;
        esac
    fi
    rm -f "$_sg_copy"
    _sg_copy=''
    [ -n "$_sg_seen" ]
}

# chezmoi's target path of this script: <dest>/<source dir>/<name without the
# run_, once_/onchange_ and before_/after_ attributes and .tmpl>.
_sg_target_path() {
    [ -n "${CHEZMOI_DEST_DIR:-}" ] && [ -n "${CHEZMOI_SOURCE_FILE:-}" ] || return 1
    _sg_base="${CHEZMOI_SOURCE_FILE##*/}"
    _sg_base="${_sg_base%.tmpl}"
    _sg_base="${_sg_base#run_}"
    _sg_base="${_sg_base#once_}"
    _sg_base="${_sg_base#onchange_}"
    _sg_base="${_sg_base#before_}"
    _sg_base="${_sg_base#after_}"
    case "$CHEZMOI_SOURCE_FILE" in
        */*) printf '%s/%s/%s\n' "${CHEZMOI_DEST_DIR%/}" "${CHEZMOI_SOURCE_FILE%/*}" "$_sg_base" ;;
        *) printf '%s/%s\n' "${CHEZMOI_DEST_DIR%/}" "$_sg_base" ;;
    esac
}

guard_start() {
    _sg_name="$1"
    _sg_dir="${XDG_STATE_HOME:-${HOME}/.local/state}/dotfiles/pending-scripts"
    _sg_cleanup=''
    _sg_signal=''
    trap _sg_exit EXIT
    trap '_sg_signal=130; exit 130' INT
    trap '_sg_signal=143; exit 143' TERM
    if [ -e "$_sg_dir/$_sg_name" ] || [ -e "$_sg_dir/$_sg_name.apply" ]; then
        rm -f "$_sg_dir/$_sg_name" "$_sg_dir/$_sg_name.apply" 2>/dev/null || true
    fi
    # A new run by chezmoi (not a retry) starts a fresh retry schedule.
    if [ "${DOTFILES_GUARD_RETRY:-}" != 1 ]; then
        rm -f "$_sg_dir/$_sg_name.retry" 2>/dev/null || true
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
