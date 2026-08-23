#!/usr/bin/env zsh
# Environment variables configuration

# ============================================================================
# Platform & Profile-based Theming
# ============================================================================

# Default values
export STARSHIP_CONFIG="${HOME}/.config/starship/starship-desktop.toml"

# Cache OS and hostname — avoids forking uname/hostname on every shell start
_OS="${OSTYPE}"
_HOST="${HOST%%.*}"

# Helper: read distro ID from /etc/os-release
_detect_distro() {
  # Read ID= from os-release without forking a subshell
  local id=""
  if [[ -f /etc/os-release ]]; then
    id="${$(grep -m1 '^ID=' /etc/os-release 2>/dev/null)#ID=}"
  fi
  echo "$id"
}

# Helper: true if running on a Raspberry Pi (hardware check)
_is_rpi() {
  [[ -f /proc/device-tree/model ]] && grep -qi "raspberry pi" /proc/device-tree/model 2>/dev/null
}

# Homebrew 6 made "ask before install/upgrade" the default in a TTY,
# which broke every scripted brew call (sysup, breww, chezmoi scripts).
# Restore the historical non-interactive behaviour everywhere.
export HOMEBREW_NO_ASK=1

# Determine OS and apply specific logic
case "${_OS}" in
  darwin*)
    # --- macOS ---
    export STARSHIP_ICON_COLOR="mauve"
    export STARSHIP_ICON=$'\uf179'
    if [[ "${_HOST}" == "jsoyer-macOS" ]]; then
      export MACHINE_PROFILE="mac-pro"
      # Mac Pro: install casks in $HOME/Applications
      export HOMEBREW_CASK_OPTS="--appdir=${HOME}/Applications"
    else
      export MACHINE_PROFILE="mac-personal"
    fi
    ;;

  linux*)
    # --- Linux ---
    _DISTRO_ID="$(_detect_distro)"

    if [[ -n "$TOOLBOX_PATH" ]] || [[ "$HOSTNAME" == *toolbx* ]]; then
      # Fedora Toolbox container
      export STARSHIP_ICON_COLOR="blue"
      export STARSHIP_ICON=$'\uf473'
      export MACHINE_PROFILE="toolbox"
      export STARSHIP_CONFIG="${HOME}/.config/starship/starship-ssh.toml"

    elif _is_rpi; then
      # Raspberry Pi devices (any OS: raspbian, ubuntu, etc.)
      export STARSHIP_ICON_COLOR="red"
      case "${_HOST}" in
        REDACTED-HOST*)
          export STARSHIP_ICON="🌐"
          ;;
        omv-*)
          export STARSHIP_ICON="🐟"
          ;;
        *)
          export STARSHIP_ICON="🍓"
          ;;
      esac
      export MACHINE_PROFILE="rpi"
      export STARSHIP_CONFIG="${HOME}/.config/starship/starship-ssh.toml"

    elif [[ "${_DISTRO_ID}" == "ubuntu" ]]; then
      # Ubuntu — server if hostname starts with ubuntu-server, otherwise desktop
      if [[ "${_HOST}" == ubuntu-server* ]]; then
        export STARSHIP_ICON_COLOR="yellow"
        export STARSHIP_ICON=$'\uf31b'
        export MACHINE_PROFILE="ubuntu-server"
        export STARSHIP_CONFIG="${HOME}/.config/starship/starship-ssh.toml"
      else
        export STARSHIP_ICON_COLOR="peach"
        export STARSHIP_ICON=$'\uf31b'
        export MACHINE_PROFILE="ubuntu-desktop"
      fi

    elif [[ "${_DISTRO_ID}" == "debian" ]]; then
      # Debian (non-RPi)
      export STARSHIP_ICON_COLOR="red"
      export STARSHIP_ICON=$'\uf306'
      export MACHINE_PROFILE="debian"
      export STARSHIP_CONFIG="${HOME}/.config/starship/starship-ssh.toml"

    elif [[ "${_DISTRO_ID}" == "omarchy" ]]; then
      # OmArchy — Arch-based desktop flavor
      export STARSHIP_ICON_COLOR="purple"
      export STARSHIP_ICON=$'\uf303'
      export MACHINE_PROFILE="omarchy"

    elif [[ "${_DISTRO_ID}" == "arch" ]]; then
      # Arch Linux — server vs desktop by hostname
      export STARSHIP_ICON_COLOR="blue"
      export STARSHIP_ICON=$'\uf303'
      if [[ "${_HOST}" == arch-server* ]]; then
        export MACHINE_PROFILE="arch-server"
        export STARSHIP_CONFIG="${HOME}/.config/starship/starship-ssh.toml"
      else
        export MACHINE_PROFILE="arch-desktop"
      fi

    else
      # Fedora — atomic by tool, then server/desktop by hostname
      export STARSHIP_ICON_COLOR="blue"
      export STARSHIP_ICON=$'\uf30a'
      if command -v rpm-ostree &>/dev/null 2>&1; then
        export MACHINE_PROFILE="fedora-atomic"
        export STARSHIP_CONFIG="${HOME}/.config/starship/starship-ssh.toml"
      elif [[ "${_HOST}" == fedora-server* ]]; then
        export MACHINE_PROFILE="fedora-server"
        export STARSHIP_CONFIG="${HOME}/.config/starship/starship-ssh.toml"
      else
        export MACHINE_PROFILE="fedora-desktop"
      fi
    fi

    unset _DISTRO_ID
    ;;

  cygwin*|msys*|mingw*)
    # --- Windows ---
    export STARSHIP_ICON_COLOR="cyan"
    export STARSHIP_ICON=$'\ue62a'
    export MACHINE_PROFILE="windows"
    ;;
esac

unset _OS _HOST

# SSH override: use compact Snazzy prompt when connected over SSH on desktops
if [[ -n "${SSH_TTY:-}" && "${STARSHIP_CONFIG}" == *"/starship-desktop.toml" ]]; then
  export STARSHIP_CONFIG="${HOME}/.config/starship/starship-ssh.toml"
fi

# Convenience boolean flags (compatible with bash env)
[[ "$OSTYPE" == darwin* ]]               && export IS_MACOS=true   || export IS_MACOS=false
[[ "$MACHINE_PROFILE" == "rpi" ]]        && export IS_RPI=true     || export IS_RPI=false
[[ "$OSTYPE" == linux* ]]                && export IS_LINUX=true   || export IS_LINUX=false
[[ "$MACHINE_PROFILE" == ubuntu* ]]      && export IS_UBUNTU=true  || export IS_UBUNTU=false
[[ "$MACHINE_PROFILE" == fedora* ]]      && export IS_FEDORA=true  || export IS_FEDORA=false
[[ "$MACHINE_PROFILE" == arch-* || "$MACHINE_PROFILE" == "omarchy" ]] && export IS_ARCH=true || export IS_ARCH=false

# ============================================================================
# Locale and language
# ============================================================================
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
export BASH_MAX_OUTPUT_LENGTH=15000

# ============================================================================
# History configuration
# ============================================================================
export HISTFILE="${HOME}/.zsh_history"
export HISTSIZE=50000
export SAVEHIST=50000
setopt EXTENDED_HISTORY
setopt HIST_EXPIRE_DUPS_FIRST
setopt HIST_IGNORE_DUPS
setopt HIST_IGNORE_SPACE
setopt HIST_VERIFY
setopt SHARE_HISTORY

# ============================================================================
# Editor configuration
# ============================================================================
if [[ "$MACHINE_PROFILE" == "rpi" ]]; then
  export EDITOR='nano'
else
  export EDITOR='nvim'
fi

# ============================================================================
# Docker configuration
# ============================================================================
export DOCKER_CONFIG="${DOCKER_CONFIG:-${HOME}/.docker}"

# ============================================================================
# Kubernetes
# ============================================================================
export KUBECONFIG="${HOME}/.kube/config"

# ============================================================================
# FZF Configuration
# ============================================================================
# FZF theme — Catppuccin Mocha for macOS/desktop, Snazzy for servers
case "${MACHINE_PROFILE:-}" in
  rpi|fedora-server|fedora-atomic|toolbox|ubuntu-server|debian)
    export FZF_DEFAULT_OPTS=" \
--color=bg+:#3a3d4d,bg:#282a36,spinner:#ff5c57,hl:#57c7ff \
--color=fg:#eff0eb,header:#57c7ff,info:#ff6ac1,pointer:#ff5c57 \
--color=marker:#f3f99d,fg+:#eff0eb,prompt:#ff6ac1,hl+:#57c7ff"
    ;;
  *)
    export FZF_DEFAULT_OPTS=" \
--color=bg+:#313244,bg:#1e1e2e,spinner:#f5e0dc,hl:#f38ba8 \
--color=fg:#cdd6f4,header:#f38ba8,info:#cba6f7,pointer:#f5e0dc \
--color=marker:#f5e0dc,fg+:#cdd6f4,prompt:#cba6f7,hl+:#f38ba8"
    ;;
esac

# FZF default command — use $+commands to avoid forking
if (( $+commands[fd] )); then
  export FZF_DEFAULT_COMMAND='fd --type f --hidden --follow --exclude .git'
elif (( $+commands[fdfind] )); then
  export FZF_DEFAULT_COMMAND='fdfind --type f --hidden --follow --exclude .git'
fi

# ============================================================================
# Bat theme
# ============================================================================
case "${MACHINE_PROFILE:-}" in
  rpi|fedora-server|fedora-atomic|toolbox|ubuntu-server|debian)
    export BAT_THEME="ansi"
    ;;
  *)
    export BAT_THEME="Catppuccin Mocha"
    ;;
esac

# ============================================================================
# LS_COLORS via vivid (matches theme per platform)
# ============================================================================
if (( $+commands[vivid] )); then
  local _vivid_theme
  case "${MACHINE_PROFILE:-}" in
    rpi|fedora-server|fedora-atomic|toolbox|ubuntu-server|debian) _vivid_theme="snazzy" ;;
    *) _vivid_theme="catppuccin-mocha" ;;
  esac
  local _vivid_cache="${HOME}/.cache/vivid/ls-colors-${_vivid_theme}.txt"
  if [[ ! -f "$_vivid_cache" ]] || [[ -n "$(find "$_vivid_cache" -mtime +7 2>/dev/null)" ]]; then
    mkdir -p "${HOME}/.cache/vivid"
    vivid generate "$_vivid_theme" > "$_vivid_cache" 2>/dev/null
  fi
  [[ -f "$_vivid_cache" ]] && export LS_COLORS="$(<"$_vivid_cache")"
fi

# ============================================================================
# GitHub token (for Claude Code MCP + tools)
# ============================================================================
# GITHUB_TOKEN: set in ~/.zsh/secrets.zsh (gitignored) or export on demand via: gh auth token
# Do NOT export here — forks a Go binary on every shell start (200-500ms on RPi)

# ============================================================================
# MCP API keys (Claude Code + OpenCode integrations)
# ============================================================================
# These environment variables are required by MCP servers configured in:
#   ~/.claude/settings.json
#   ~/.config/opencode/opencode.json
#
# All API keys belong in ~/.zsh/secrets.zsh (gitignored, never tracked).
# See secrets.zsh for the list of required variables per MCP server.

# ============================================================================
# chezmoi-autoupdate notifications (in secrets.zsh)
# ============================================================================
# CHEZMOI_NTFY_TOPIC      — ntfy topic name (e.g., chezmoi-fleet-xxxx)
# CHEZMOI_NTFY_URL        — ntfy server URL (default: https://ntfy.sh)
#                            Use Tailscale IP for self-hosted: http://100.x.x.x:8080
# CHEZMOI_NTFY_TOKEN      — ntfy auth token (for self-hosted with auth-default-access: deny-all)
# TELEGRAM_BOT_TOKEN      — Telegram bot token
# TELEGRAM_CHAT_ID        — Telegram chat/channel ID
# DISCORD_WEBHOOK_URL     — Discord incoming webhook URL

# ============================================================================
# Telemetry opt-out
# ============================================================================
export OPENSPEC_TELEMETRY=0
# export DO_NOT_TRACK=1
