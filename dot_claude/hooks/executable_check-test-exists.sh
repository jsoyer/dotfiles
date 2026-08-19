#!/usr/bin/env bash
set -euo pipefail
trap 'echo "HOOK CRASH: $0 line $LINENO" >&2; exit 2' ERR

# PreToolUse(Write|Edit) hook: Enforce TDD by blocking production code edits
# when no corresponding test file exists.
#
# Language-universal — supports all major languages via lib/detect-project.sh.
#
# To add a new language: update is_test_file(), find_test_candidates(),
# and has_test_infra() in lib/detect-project.sh.
#
# Exit codes:
#   0 — allow (test exists, or file is not production code)
#   2 — block (production file has no corresponding test)

# Read JSON input from stdin
INPUT=$(cat)

# Extract file_path — try jq first, fall back to bash regex
if command -v jq &>/dev/null; then
  FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // .tool_input.path // empty' 2>/dev/null)
else
  if [[ "$INPUT" =~ \"file_path\":\"(([^\"\\]|\\.)*)\" ]]; then
    FILE_PATH="${BASH_REMATCH[1]}"
    FILE_PATH="${FILE_PATH//\\\"/\"}"
    FILE_PATH="${FILE_PATH//\\\\/\\}"
  else
    exit 0
  fi
fi

if [ -z "${FILE_PATH:-}" ]; then
  exit 0
fi

# Resolve project directory
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"

# Make absolute.
# Prefer the CURRENT working directory over PROJECT_DIR: an agent working inside
# .claude/worktrees/agent-*/ receives a relative path, and prefixing it with
# CLAUDE_PROJECT_DIR (the ORIGINAL checkout) lands it in the wrong tree. The
# manifest walk then finds nothing, has_test_infra sees the outer root, and the
# hook falsely reports "no test infrastructure" -- which soft-blocked every
# web/** edit for a whole frontend sprint even though web/package.json declares
# a test script. Fall back to PROJECT_DIR when the cwd-relative path is absent.
if [[ "$FILE_PATH" != /* ]]; then
  if [ -e "${PWD}/${FILE_PATH}" ]; then
    FILE_PATH="${PWD}/${FILE_PATH}"
  else
    FILE_PATH="$PROJECT_DIR/$FILE_PATH"
  fi
fi

# Source shared detection library
source ~/.claude/hooks/lib/detect-project.sh
source ~/.claude/hooks/lib/approvals.sh 2>/dev/null || true
source ~/.claude/hooks/lib/hook-logger.sh 2>/dev/null || true

# === SKIP CONDITIONS ===

# Skip non-code files
if ! is_code_file "$FILE_PATH"; then
  exit 0
fi

# Skip files that ARE test files already
if is_test_file "$FILE_PATH"; then
  exit 0
fi

# Skip config, setup, and infrastructure files
if is_config_file "$FILE_PATH"; then
  exit 0
fi

# Skip generated/vendor/build directories
if is_generated_path "$FILE_PATH"; then
  exit 0
fi

# Skip type declaration files (TypeScript)
case "$FILE_PATH" in
  *.d.ts) exit 0 ;;
esac

# Skip pure type/interface files in domain/types directories (no runtime behavior)
case "$FILE_PATH" in
  */domain/types/*.ts|*/domain/types/index.ts) exit 0 ;;
esac

# Skip CSS/style-only files
case "$FILE_PATH" in
  *.css|*.scss|*.less|*.styles.ts|*.styled.ts) exit 0 ;;
esac

# Skip entry points (index.ts, main.rs, __init__.py, etc.) — but only if they're short.
# Entry points with >20 lines likely contain real logic and should have tests.
if is_entry_point "$FILE_PATH"; then
  if [ -f "$FILE_PATH" ]; then
    LINE_COUNT=$(wc -l < "$FILE_PATH" 2>/dev/null || echo 0)
    if [ "$LINE_COUNT" -le 20 ]; then
      exit 0
    fi
    # >20 lines: fall through to TDD enforcement
  else
    # File doesn't exist yet — allow creation of entry points
    exit 0
  fi
fi

# Detect the file's language
EXT="${FILE_PATH##*.}"
FILE_LANG=$(lang_for_extension "$EXT")

# === NO TEST INFRA: EDUCATIONAL SOFT-BLOCK for production code ===
#
# If we reach here, the file IS production code (passed all skip conditions).
# If the project has no test infrastructure at all, emit an educational soft-block
# instead of silently passing — but ONLY for files inside recognized production
# directories (src/, app/, lib/, server/, api/, pages/, etc.) and only when
# inside a real project (detected by a manifest file walking up).
#
is_in_production_dir() {
  local fp="$1"
  case "$fp" in
    # Production directories: trigger educational soft-block
    */src/*|*/app/*|*/lib/*|*/server/*|*/api/*|*/pages/*) return 0 ;;
    */pkg/*|*/cmd/*|*/internal/*|*/core/*|*/services/*|*/handlers/*) return 0 ;;
    */controllers/*|*/models/*|*/views/*|*/components/*|*/features/*) return 0 ;;
    # Test/doc/config directories: skip
    */tests/*|*/__tests__/*|*/test/*|*/spec/*) return 1 ;;
    */docs/*|*/.config/*|*/.claude/*) return 1 ;;
    *) return 1 ;;
  esac
}

# Find project root by walking up from file looking for a manifest
find_project_root() {
  local dir
  dir="$(dirname "$1")"
  while [ "$dir" != "/" ] && [ "$dir" != "$HOME" ]; do
    if [ -f "$dir/package.json" ] || [ -f "$dir/Cargo.toml" ] || \
       [ -f "$dir/go.mod" ] || [ -f "$dir/pyproject.toml" ] || \
       [ -f "$dir/setup.py" ] || [ -f "$dir/Gemfile" ] || \
       [ -f "$dir/mix.exs" ] || [ -f "$dir/pom.xml" ] || \
       [ -f "$dir/build.gradle" ] || [ -f "$dir/build.gradle.kts" ]; then
      echo "$dir"
      return 0
    fi
    dir="$(dirname "$dir")"
  done
  return 1
}

# Walk up from the edited file to find the nearest manifest root.
# In monorepos (e.g. noxys/noxys-api/go.mod), CLAUDE_PROJECT_DIR points at the
# repo root but the manifest lives in a sub-package. Use the per-file manifest
# root as the source of truth for has_test_infra so Go/Rust/etc. convention-
# based infra (go.mod, Cargo.toml) is detected even in nested packages.
DETECTED_ROOT=$(find_project_root "$FILE_PATH") || DETECTED_ROOT=""
EFFECTIVE_ROOT="${DETECTED_ROOT:-$PROJECT_DIR}"

if ! has_test_infra "$EFFECTIVE_ROOT" "$FILE_LANG"; then
  # Only soft-block if file is in a production directory AND inside a real project
  if is_in_production_dir "$FILE_PATH"; then
    if [ -n "$DETECTED_ROOT" ]; then
      # File is inside a real project with no test infra — educational soft-block
      PENDING_DIR="${HOME}/.claude/hooks/.pending"
      APPROVAL_DIR="${HOME}/.claude/hooks/.approvals"
      mkdir -p "$PENDING_DIR" "$APPROVAL_DIR" 2>/dev/null || true

      MSG="No test infrastructure detected (no package.json test script, no pytest.ini, no cargo test, no go test). Production code without tests accumulates risk. Set up tests first, or approve to proceed anyway (valid 5 min)."
      CMD_HASH=$(printf '%s' "no-test-infra-$FILE_PATH" | cksum 2>/dev/null | cut -d' ' -f1) || CMD_HASH="no-test-infra-fallback"

      # Check for existing approval token (5-min TTL)
      if [ -f "$APPROVAL_DIR/$CMD_HASH" ]; then
        APPROVAL_TIME=$(stat -c %Y "$APPROVAL_DIR/$CMD_HASH" 2>/dev/null || stat -f %m "$APPROVAL_DIR/$CMD_HASH" 2>/dev/null || echo 0)
        NOW=$(date +%s)
        if [ $((NOW - APPROVAL_TIME)) -lt 300 ]; then
          rm -f "$APPROVAL_DIR/$CMD_HASH" "$PENDING_DIR/$CMD_HASH" 2>/dev/null || true
          exit 0  # Approved — proceed
        fi
        rm -f "$APPROVAL_DIR/$CMD_HASH" 2>/dev/null || true
      fi

      # Emit soft-block using shared helper if available, else inline
      if command -v emit_soft_block >/dev/null 2>&1; then
        emit_soft_block "check-test-exists" "$MSG" "$FILE_PATH" "$PENDING_DIR" "$CMD_HASH"
      else
        mkdir -p "$PENDING_DIR" 2>/dev/null || true
        {
          printf 'Reason: %s\n' "$MSG"
          printf 'Command: %s\n' "$FILE_PATH"
          printf 'Time: %s\n' "$(date -Iseconds 2>/dev/null || date)"
        } > "$PENDING_DIR/$CMD_HASH" 2>/dev/null || true
        printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"SOFT_BLOCK_APPROVAL_NEEDED: %s"}}\n' "$MSG"
        exit 0
      fi
    fi
  fi
  exit 0
fi

# === TEST FILE DISCOVERY ===

# Use EFFECTIVE_ROOT (set above from the nearest manifest), NOT PROJECT_DIR.
# CLAUDE_PROJECT_DIR points at the ORIGINAL checkout, so for an agent working
# inside .claude/worktrees/agent-*/ every candidate path lands in the wrong
# tree and a legitimately test-first file is falsely blocked.
# This has been fixed on the DEPLOYED copy four times and reverted every time
# by `chezmoi apply` — the fix belongs here, in the chezmoi source.
find_test_candidates "$FILE_PATH" "$EFFECTIVE_ROOT"

# Check if any test file exists
for candidate in "${TEST_CANDIDATES[@]}"; do
  if [ -f "$candidate" ]; then
    exit 0  # Test exists — allow the edit
  fi
done

# === RUST SPECIAL CASE: inline tests ===
# Rust commonly uses #[cfg(test)] mod tests { ... } in the same file.
# If the source file exists and contains inline tests, allow the edit.
if [ "$FILE_LANG" = "rust" ] && [ -f "$FILE_PATH" ]; then
  if grep -q '#\[cfg(test)\]' "$FILE_PATH" 2>/dev/null; then
    exit 0
  fi
fi

# === ZIG SPECIAL CASE: inline tests ===
# Zig uses `test "name" { ... }` blocks inline.
if [ "$FILE_LANG" = "zig" ] && [ -f "$FILE_PATH" ]; then
  if grep -q '^test "' "$FILE_PATH" 2>/dev/null; then
    exit 0
  fi
fi

# No test file found — BLOCK
log_hook_event "check-test-exists" "blocked" "$FILE_PATH"
{
  echo "BLOCKED: TDD enforcement — no test file found for production code."
  echo "File: $FILE_PATH"
  echo "Language: ${FILE_LANG:-unknown}"
  echo ""
  echo "Write the test file FIRST (Red step), then edit the production code."
  echo "Expected test file in one of:"
  # Show first 4 candidates
  for candidate in "${TEST_CANDIDATES[@]:0:4}"; do
    echo "  - ${candidate#$PROJECT_DIR/}"
  done
  if [ "$FILE_LANG" = "rust" ]; then
    echo "  - Or add #[cfg(test)] mod tests { ... } inline in the source file"
  fi
  if [ "$FILE_LANG" = "zig" ]; then
    echo "  - Or add test \"name\" { ... } inline in the source file"
  fi
  echo ""
  echo "To skip: this file may need to be added to the skip list in check-test-exists.sh"
} >&2
exit 2
