#!/usr/bin/env sh
# Shared aliases and functions - sourced by bash and zsh
# Shell-specific aliases go in dot_zsh/10-aliases.zsh or dot_bash/10-aliases.bash

# ============================================================================
# Modern CLI tool replacements
# ============================================================================
# Neovim with raised file descriptor limit
nvim() {
  ulimit -n 4096
  command nvim "$@"
}
alias vim='nvim'
alias v='nvim'
alias la='tree'
alias cat='bat'
alias catp='bat --plain'
alias http='xh'
alias asr='atuin scripts run'
[[ "${IS_MACOS:-false}" == "true" ]] && alias as='aerospace'

# Eza (modern ls replacement)
alias ls='eza --color=always --icons'
alias ll='eza -l --color=always --icons --git -a'
alias l='eza -l --icons --git -a'
alias lt='eza --tree --level=2 --long --icons --git'
alias ltree='eza --tree --level=2 --icons --git'
alias zl='eza -lagX --icons --color=always'

# ============================================================================
# System
# ============================================================================
alias cl='clear'

# Toolbox - enter with zsh
alias tbx='/usr/bin/toolbox run zsh'

# Toolbox shortcuts (Fedora Atomic host only, not inside a toolbox)
if command -v rpm-ostree &>/dev/null && [[ ! -f /.toolboxenv ]] && [[ -z "$TOOLBOX_PATH" ]]; then
    _tbx_enter() {
        local name="$1"
        if toolbox run --container "$name" sh -c 'command -v zsh' &>/dev/null 2>&1; then
            toolbox run --container "$name" zsh
        else
            toolbox enter "$name"
        fi
    }
    fedora() { _tbx_enter "fedora-$(rpm -E %fedora)"; }
    arch() { _tbx_enter arch-rolling; }
fi

# ============================================================================
# Navigation
# ============================================================================
alias ..='cd ..'
alias ...='cd ../..'
alias ....='cd ../../..'
alias .....='cd ../../../..'
alias ......='cd ../../../../..'
[[ "${IS_MACOS:-false}" == "true" ]] && alias iclouddrive='cd ~/Library/Mobile\ Documents/com~apple~CloudDocs/'

# ============================================================================
# Git
# ============================================================================
alias gc='git commit -m'
alias gca='git commit -a -m'
alias gp='git push origin HEAD'
alias gpu='git pull origin'
alias gst='git status'
alias glog="git log --graph --topo-order --pretty='%w(100,0,6)%C(yellow)%h%C(bold)%C(black)%d %C(cyan)%ar %C(green)%an%n%C(bold)%C(white)%s %N' --abbrev-commit"
alias gdiff='git diff'
alias gco='git checkout'
alias gb='git branch'
alias gba='git branch -a'
alias gadd='git add'
alias ga='git add -p'
alias gcoall='git checkout -- .'
alias gr='git remote'
alias gre='git reset'

# ============================================================================
# Docker / Podman (legacy — see conditional dc*/dps aliases below)
# ============================================================================
alias dco='docker compose'
alias dl='docker ps -l -q'

# docker-compose -> docker compose (function for compatibility)
docker-compose() {
    docker compose "$@"
}

# Podman Compose
podman-compose() {
    podman compose "$@"
}

# ============================================================================
# Kubernetes
# ============================================================================
alias k='kubectl'
alias ka='kubectl apply -f'
alias kg='kubectl get'
alias kd='kubectl describe'
alias kdel='kubectl delete'
alias kl='kubectl logs -f'
alias kgpo='kubectl get pod'
alias kgd='kubectl get deployments'
alias kc='kubectx'
alias kns='kubens'
alias ke='kubectl exec -it'
alias kcns='kubectl config set-context --current --namespace'

# ============================================================================
# Security & Pentesting tools (not on mac-pro)
# ============================================================================
if [[ "$MACHINE_PROFILE" != "mac-pro" ]]; then
  command -v gobuster &>/dev/null && alias gobust='gobuster dir --wordlist ~/security/wordlists/diccnoext.txt --wildcard --url'
  command -v dirsearch &>/dev/null && alias dirsearch='python dirsearch.py -w db/dicc.txt -b -u'
  [[ -x ~/hacking/tools/massdns/bin/massdns ]] && alias massdns='~/hacking/tools/massdns/bin/massdns -r ~/hacking/tools/massdns/lists/resolvers.txt -t A -o S bf-targets.txt -w livehosts.txt -s 4000'
  alias server='python -m http.server 4445'
  command -v ngrok &>/dev/null && alias tunnel='ngrok http 4445'
  command -v ffuf &>/dev/null && alias fuzz='ffuf -w ~/hacking/SecLists/content_discovery_all.txt -mc all -u'
  command -v nmap &>/dev/null && alias nm='nmap -sC -sV -oN nmap'
fi

# ============================================================================
# SSH wrapper for tmux window naming + Kitty kitten ssh
# ============================================================================
ssh() {
  # Use kitten ssh when running inside Kitty
  local ssh_cmd=(command ssh)
  [[ "$TERM" == "xterm-kitty" ]] && ssh_cmd=(kitten ssh)

  # Extract hostname from ssh arguments
  local host=""
  for arg in "$@"; do
    # Skip flags
    [[ "$arg" == -* ]] && continue
    # First non-flag argument is the destination
    if [[ "$arg" == *@* ]]; then
      host="${arg##*@}"  # user@host -> host
    else
      host="$arg"
    fi
    break
  done

  # Remove domain if present (user@host.domain -> host)
  host="${host%%.*}"

  # Rename tmux window if in tmux
  if [[ -n "$TMUX" ]] && [[ -n "$host" ]]; then
    tmux rename-window "$host"
    "${ssh_cmd[@]}" "$@"
    # Restore window name after SSH exits
    tmux rename-window "${SHELL_NAME:-sh}"
  else
    "${ssh_cmd[@]}" "$@"
  fi
}

# Sync local SSH config to 1Password (macOS only)
if [[ "$OSTYPE" == darwin* ]] && command -v op &>/dev/null; then
  alias ssh-sync='op document edit --vault "Private" "SSH Config" ~/.ssh/config && echo "SSH config synced to 1Password"'
fi
alias sshpw='ssh -o PreferredAuthentications=password'

# ============================================================================
# Homebrew (via breww wrapper) + Mac App Store (via masw)
# ============================================================================
alias b='breww'
if [[ "$OSTYPE" == darwin* ]]; then
    mas() { command masw "$@"; }
fi
alias bi='breww install'
alias bu='breww update'
alias bup='breww upgrade'
alias bcu='breww cu -a' # Uses brew-cask-upgrade
alias bs='breww search'
alias bl='breww list'
alias brm='breww uninstall'
alias bci='breww cleanup'
alias binfo='breww info'
alias bdo='breww doctor'
alias bdep='brew-deprecated'
alias buse='brew-usage' # Taux d'utilisation Formulae/Casks

# ============================================================================
# Package manager wrappers
# ============================================================================
if [[ "${IS_LINUX:-false}" == "true" ]] && [[ "${MACHINE_PROFILE:-}" != fedora* ]]; then
  apt() { command aptw "$@"; }
fi

if [[ "${IS_FEDORA:-false}" == "true" ]] && [[ "${MACHINE_PROFILE:-}" != "fedora-atomic" ]]; then
  dnf() { command dnfw "$@"; }
  yum() { command dnfw "$@"; }
fi

# Arch Linux package manager wrappers
if [[ "${MACHINE_PROFILE:-}" == arch-desktop || "${MACHINE_PROFILE:-}" == arch-server || "${MACHINE_PROFILE:-}" == "omarchy" ]]; then
    pacman() { pacmanw "$@"; }
fi

if [[ "${MACHINE_PROFILE:-}" == arch-desktop || "${MACHINE_PROFILE:-}" == "omarchy" ]]; then
    yay() { yayw "$@"; }
fi

# Ubuntu snap wrapper
if [[ "${IS_UBUNTU:-false}" == "true" ]]; then
    snap() { command snapw "$@"; }
fi

# Fedora Atomic wrapper
if [[ "${MACHINE_PROFILE:-}" == fedora-atomic ]]; then
    function rpm-ostree() { ostreew "$@"; }
fi

# ============================================================================
# Git (Additions)
# ============================================================================
alias gs='git status -s'
alias gsw='git switch'
alias gswc='git switch -c'
alias grs='git restore'
alias grbi='git rebase -i'
alias gcl='git clone'

# ============================================================================
# Chezmoi
# ============================================================================
alias c='chezmoi'
alias cdiff='chezmoi diff'
alias cedit='chezmoi edit'
alias cadd='chezmoi add'
alias creadd='chezmoi re-add'
alias cs='chezmoi status'
alias ccd='chezmoi cd'

# Auto-update monitoring
alias cmstatus='jq . ~/.cache/chezmoi-autoupdate/status.json 2>/dev/null || echo "No status yet"'
alias cmlog='cat ~/.cache/chezmoi-autoupdate/last-run.log 2>/dev/null || echo "No logs yet"'
alias cmdiff='chezmoi diff | delta 2>/dev/null || chezmoi diff'
alias cmchangelog='git -C ~/.local/share/chezmoi log --oneline -20'

# Chezmoi apply/update with verbose mode
ca() {
  chezmoi apply -v "$@"
}

cu() {
  chezmoi update -v "$@"
}

# Chezmoi purge (remove chezmoi source + config, keep deployed files)
cpurge() {
  echo "WARNING: This will remove chezmoi source directory and config."
  echo "  - Deletes: ~/.local/share/chezmoi (source repo)"
  echo "  - Deletes: ~/.config/chezmoi/chezmoi.toml (config)"
  echo "  - Keeps:   All deployed dotfiles in your home directory"
  echo ""
  echo -n "Are you sure? (y/N) "
  read -r reply
  if [[ "$reply" =~ ^[Yy]$ ]]; then
    chezmoi purge --force
    echo "chezmoi purged."
  else
    echo "Aborted."
  fi
}

# Chezmoi destroy (purge + remove ALL managed files)
cdestroy() {
  echo "DANGER: This will remove chezmoi AND all managed dotfiles!"
  echo "  - Deletes: ~/.local/share/chezmoi (source repo)"
  echo "  - Deletes: ~/.config/chezmoi/chezmoi.toml (config)"
  echo "  - Deletes: ALL files managed by chezmoi in your home"
  echo ""
  echo -n "Type 'destroy' to confirm: "
  read -r reply
  if [[ "$reply" == "destroy" ]]; then
    chezmoi destroy --force
    echo "chezmoi destroyed. All managed files removed."
  else
    echo "Aborted."
  fi
}

# ============================================================================
# Claude Code
# ============================================================================
alias cc='claude --dangerously-skip-permissions'
alias ccc='claude --dangerously-skip-permissions -c'
alias cco='claude --model opus'
alias ccs='claude --model sonnet'
alias cch='claude --model haiku'

# AI Context Manager
if command -v aictx &>/dev/null; then
  # aictx is the binary name now
  alias cctx='aictx'  # compat alias
fi

# ============================================================================
# fdupes (duplicate file finder)
# ============================================================================
alias dup='fdupes -r'
alias dupsize='fdupes -rS'
alias dupsum='fdupes -rm'
dupdel() {
  echo "WARNING: this will DELETE duplicate files (keeping one copy) in: ${*:-.}"
  echo -n "Continue? (y/N) "
  read -r reply
  if [[ "$reply" =~ ^[Yy]$ ]]; then
    fdupes -rdN "$@"
  else
    echo "Aborted."
  fi
}

# ============================================================================
# Tmux
# ============================================================================
alias t='tmux'
alias ta='tmux attach -t'
alias tl='tmux list-sessions'
alias tk='tmux kill-session -t'
alias tns='tmux new-session -s'

# ============================================================================
# lazygit / lazydocker
# ============================================================================
alias lg='lazygit'
alias ld='lazydocker'

# ============================================================================
# Disk / System
# ============================================================================
if command -v dust &>/dev/null; then
  alias du='dust'
fi
if command -v duf &>/dev/null; then
  alias df='duf'
fi
if command -v btop &>/dev/null; then
  alias top='btop'
fi
if command -v procs &>/dev/null; then
  alias ps='procs'
fi
alias path='echo "$PATH" | tr ":" "\n"'

# ============================================================================
# Markdown (glow)
# ============================================================================
if command -v glow &>/dev/null; then
  alias md='glow'
fi

# ============================================================================
# Search (ripgrep / fd)
# ============================================================================
alias rgf='rg --files-with-matches'
alias rgi='rg --ignore-case'
alias fdf='fd --type f'
alias fdd='fd --type d'

# ============================================================================
# Python (uv / poetry / venv)
# ============================================================================
# uv
alias uvi='uv init'
alias uva='uv add'
alias uvr='uv run'
alias uvs='uv sync'
alias uvp='uv pip'
alias uvpi='uv pip install'
alias uvvenv='uv venv'

# poetry
alias po='poetry'
alias poi='poetry install'
alias poa='poetry add'
alias por='poetry run'
alias pos='poetry shell'
alias pou='poetry update'
alias pol='poetry lock'

# venv shortcuts
venv() {
  uv venv "${1:-.venv}"
}
activate() {
  local dir="${1:-.venv}"
  if [[ -f "$dir/bin/activate" ]]; then
    source "$dir/bin/activate"
  else
    echo "No virtualenv found at $dir/bin/activate"
    return 1
  fi
}

# ============================================================================
# Misc
# ============================================================================
mkd() {
  mkdir -p "$@" && cd "${@: -1}" || return
}

sysup() {
  local os
  case "$OSTYPE" in
    darwin*) os="darwin" ;;
    linux*)  os="linux" ;;
    cygwin*|msys*|mingw*) os="windows" ;;
    *) return ;;
  esac

  # sysup doit tourner sans surveillance (elle est appelee par `cup`). Chaque
  # gestionnaire se tait a sa facon :
  #   NONINTERACTIVE        -> Homebrew n'ouvre aucun prompt (casks, sudo)
  #   HOMEBREW_NO_ASK       -> desactive le mode "ask" de brew, actif PAR DEFAUT
  #                            depuis peu : il affiche le plan puis demande
  #                            "Do you want to proceed? [y/n]". NONINTERACTIVE
  #                            ne le couvre pas. Le prompt est saute sans TTY,
  #                            donc invisible depuis un timer mais bloquant
  #                            quand sysup est lance depuis un terminal.
  #   HOMEBREW_NO_ENV_HINTS -> supprime les hints de fin d'operation
  #   DEBIAN_FRONTEND       -> dpkg ne demande rien sur les fichiers de conf
  # Portee limitee a la fonction : `local -x` exporte sans polluer le shell,
  # donc un `bup` lance a la main garde sa confirmation.
  local -x NONINTERACTIVE=1
  local -x HOMEBREW_NO_ASK=1
  local -x HOMEBREW_NO_ENV_HINTS=1
  local -x DEBIAN_FRONTEND=noninteractive

  # oh-my-zsh : on appelle l'updater officiel directement plutot que la fonction
  # `omz`, qui n'existe que dans une session zsh interactive. upgrade.sh est non
  # interactif par defaut (le mode interactif demande -i) ; -v minimal limite le
  # bruit. Independant de l'OS, donc hors du case ci-dessous.
  local omz_dir="${ZSH:-$HOME/.oh-my-zsh}"
  if [ -x "$omz_dir/tools/upgrade.sh" ]; then
    echo "💤 Updating oh-my-zsh..."
    "$omz_dir/tools/upgrade.sh" -v minimal || true
  fi

  case "$os" in
    darwin)
      bup
      # `bcu` = `breww cu -a` : brew-cask-upgrade demande une confirmation par
      # cask sans -y. On appelle donc la commande complete ici plutot que
      # l'alias, pour ne pas rendre `bcu` muet quand tu l'utilises a la main.
      breww cu -a -y
      if command -v mas &>/dev/null; then
        echo "📱 Updating App Store apps..."
        mas upgrade
      fi
      # Les CLI IA n'etaient mises a jour que sur Linux — oubli, pas un choix.
      # Condition POSITIVE sur mac-personal, et non `!= mac-pro` comme ailleurs
      # dans ce fichier : MACHINE_PROFILE n'est pas exporte par tous les shells
      # (nushell ne fait que le lire). Une variable vide doit exclure la machine
      # de travail, pas l'inclure — on ne met pas a jour d'outils IA dessus.
      if [ "${MACHINE_PROFILE:-}" = "mac-personal" ]; then
        update-ai
      fi
      ;;
    linux)
      case "${MACHINE_PROFILE:-}" in
        rpi|ubuntu-desktop|ubuntu-server|debian)
          echo "📦 Updating apt packages..."
          sudo apt-get update && sudo apt-get dist-upgrade -y && sudo apt-get autoremove -y
          ;;
        arch-desktop|arch-server|omarchy)
          echo "📦 Updating pacman packages..."
          sudo pacman -Syu --noconfirm
          if command -v yay &>/dev/null; then
            echo "📦 Updating AUR packages..."
            yay -Sua --noconfirm
          fi
          ;;
        fedora-desktop|fedora-server|toolbox)
          echo "📦 Updating dnf packages..."
          sudo dnf upgrade --refresh -y
          ;;
        fedora-atomic)
          echo "🔒 Updating Fedora Atomic..."
          rpm-ostree upgrade
          ;;
      esac

      if command -v flatpak &>/dev/null; then
        echo "📦 Updating Flatpak apps..."
        # -y seul ne couvre pas les questions de choix (remote/version) :
        # --noninteractive est le mode explicitement prevu pour l'automatisation.
        flatpak update --noninteractive -y
      fi

      if command -v brew &>/dev/null; then
        eval "$(brew shellenv)"
        echo "🍺 Updating Linuxbrew packages..."
        brew update && brew upgrade && brew cleanup
      fi

      update-ai
      ;;
    windows)
      echo "🪣 Updating Scoop packages..."
      scoop update --all
      ;;
  esac
}

# Update CLI AI tools — table pilotee, voir _AI_TOOLS ci-dessous
# Format : "commande|update integre|repli"   (champ vide = non applicable)
#
# Deux couches distinctes, relevees sur REDACTED-HOST le 2026-08-21 :
#   BINAIRE    -> l'outil lui-meme
#   EXTENSIONS -> ses plugins, que l'updater du binaire NE touche pas
#
# Un updater integre passe devant Homebrew, MEME quand l'outil vient de brew :
# brew livrait cline 3.0.3 quand l'editeur en etait a 3.0.56, et gemini-cli
# 0.46.0 contre 0.56.0. L'etape brew de sysup tournant AVANT update-ai, si brew
# reinstalle une version plus ancienne l'updater la redepasse dans la foulee —
# chaque run converge vers la derniere version.
_AI_TOOLS=(
  "claude|claude update|"
  "codex|codex update|npm update -g @openai/codex"
  "cursor-agent|cursor-agent update|"
  "grok|grok update|"
  "copilot|copilot update|"
  "kilo|kilo upgrade|"
  "pi|pi update --all --no-approve|"
)

# VERIFIE EMPIRIQUEMENT le 2026-08-21 : les updaters integres REFUSENT d'agir
# quand l'outil vient de brew. Ils detectent la source d'installation et
# s'effacent — `qwen update` se contente d'afficher la commande npm a lancer,
# `opencode upgrade` dit "Using method: brew -> skipped", et `kimi upgrade`
# affiche "Detected install source: homebrew" en ajoutant lui-meme que les
# sources tierces sont en retard. Les laisser dans la table les ferait compter
# comme "mis a jour" alors que rien ne se passe : exactement le faux positif
# qu'on cherche a eviter. Ils restent donc a l'etape brew de sysup.
# A reactiver tels quels le jour ou ils sortiront des Brewfiles :
#   "qwen|qwen update|"
#   "opencode|opencode upgrade|"
#   "kimi|kimi upgrade|"

# Outils dont les EXTENSIONS se mettent a jour separement du binaire.
# gemini : binaire sans updater (il reste sur brew), extensions couvertes.
# pi n'y figure pas : son --all ci-dessus les traite deja.
_AI_EXTENSIONS=(
  "gemini|gemini extensions update --all"
)

# Volontairement absents, laisses a l'etape brew de sysup :
#   gemini, cline -> aucune commande de mise a jour
#   vibe          -> --check-upgrade installe mais DEMANDE CONFIRMATION
# Non couverts, faute de commande groupee cote editeur :
#   les plugins npm d'opencode et de kilo
#
# Outils connus SANS route verifiee. On ne les met PAS a jour — on signale
# seulement leur presence, pour qu'un outil installe demain ne reste pas fige
# en silence. Leur route sera ajoutee a _AI_TOOLS une fois verifiee a
# l'execution (et pas deduite de leur --help : trois commandes annoncees comme
# des updaters se contentaient en realite de conseiller).
# ⚠ "q" et "amp" sont des noms generiques : un faux positif reste possible si
# une autre commande porte ce nom sur la machine.
_AI_UNROUTED=(
  "antigravity|Antigravity"
  "q|Amazon Q CLI"
  "aider|Aider"
  "goose|Goose"
  "roo|Roo Code"
  "amp|Amp"
)

# update-ai [--dry-run]   : --dry-run affiche la route retenue sans rien lancer
update-ai() {
  local dry=0
  [ "${1:-}" = "--dry-run" ] && dry=1

  local entry cmd self fallback action
  local label
  local updated=0 absent=0 failed=0 unrouted=0

  echo "🤖 Updating CLI AI tools..."

  for entry in "${_AI_TOOLS[@]}"; do
    cmd="${entry%%|*}"
    self="${entry#*|}"; self="${self%%|*}"
    fallback="${entry##*|}"

    if ! command -v "$cmd" &>/dev/null; then
      absent=$((absent + 1))
      [ "$dry" -eq 1 ] && printf "  %-13s %s\n" "$cmd" "absent"
      continue
    fi

    if [ -n "$self" ]; then
      action="$self"
    elif [ -n "$fallback" ]; then
      action="$fallback"
    else
      absent=$((absent + 1))
      continue
    fi

    if [ "$dry" -eq 1 ]; then
      printf "  %-13s %s\n" "$cmd" "$action"
      continue
    fi

    echo "  🤖 ${cmd}"
    # Un updater casse ne doit jamais interrompre les suivants.
    if eval "$action"; then
      updated=$((updated + 1))
    else
      failed=$((failed + 1))
      echo "     ⚠ ${cmd} : echec de la mise a jour, on continue" >&2
    fi
  done

  for entry in "${_AI_EXTENSIONS[@]}"; do
    cmd="${entry%%|*}"
    action="${entry#*|}"
    if ! command -v "$cmd" &>/dev/null; then
      [ "$dry" -eq 1 ] && printf "  %-13s %s\n" "${cmd} ext" "absent"
      continue
    fi

    if [ "$dry" -eq 1 ]; then
      printf "  %-13s %s\n" "${cmd} ext" "$action"
      continue
    fi

    echo "  🧩 ${cmd} (extensions)"
    if eval "$action"; then
      updated=$((updated + 1))
    else
      failed=$((failed + 1))
      echo "     ⚠ ${cmd} extensions : echec, on continue" >&2
    fi
  done

  # Passe de decouverte : ni installation ni mise a jour, juste un signalement.
  for entry in "${_AI_UNROUTED[@]}"; do
    cmd="${entry%%|*}"
    label="${entry#*|}"
    command -v "$cmd" &>/dev/null || continue
    unrouted=$((unrouted + 1))
    echo "  ⚠ ${label} (${cmd}) installe, mais aucune route dans update-ai" >&2
  done

  [ "$dry" -eq 1 ] && return 0
  if [ "$unrouted" -gt 0 ]; then
    echo "  → ${updated} mis a jour, ${absent} absents, ${failed} en echec, ${unrouted} sans route"
  else
    echo "  → ${updated} mis a jour, ${absent} absents, ${failed} en echec"
  fi
}

# Chezmoi update + package updates
cup() {
  cu "$@"
  sysup
  dcua "$HOME"
  echo "✅ Update complete!"
}

# ============================================================================
# Docker / Podman Compose
# ============================================================================
if command -v docker &>/dev/null; then
  alias dps='docker ps --format "table {{.Names}}\t{{.ID}}\t{{.Status}}\t{{.Ports}}\t{{.Image}}"'
  alias dpsa='docker container ls -a --format "table {{.Names}}\t{{.ID}}\t{{.State}}\t{{.Status}}\t{{.Ports}}\t{{.Image}}"'
  alias dcpl='docker compose pull'
  alias dcup='docker compose up -d'
  alias dcl='docker compose logs -f'
  alias dcd='docker compose down'
  alias dcr='docker compose restart'
  alias dcp='docker compose ps'
  alias dce='docker compose exec'
  alias dcb='docker compose build'
elif command -v podman &>/dev/null; then
  alias dps='podman ps --format "table {{.Names}}\t{{.ID}}\t{{.Status}}\t{{.Ports}}\t{{.Image}}"'
  alias dpsa='podman container ls -a --format "table {{.Names}}\t{{.ID}}\t{{.State}}\t{{.Status}}\t{{.Ports}}\t{{.Image}}"'
  alias dcpl='podman compose pull'
  alias dcup='podman compose up -d'
  alias dcl='podman compose logs -f'
  alias dcd='podman compose down'
  alias dcr='podman compose restart'
  alias dcp='podman compose ps'
  alias dce='podman compose exec'
  alias dcb='podman compose build'
fi

dcua() {
  local base="${1:-.}"
  local runtime=""

  if command -v docker &>/dev/null && docker info &>/dev/null 2>&1; then
    runtime="docker"
  elif command -v podman &>/dev/null && podman info &>/dev/null 2>&1; then
    runtime="podman"
  else
    echo "No container runtime found."
    return 1
  fi

  local updated=0
  local compose_file

  for dir in "$base"/*/; do
    if [[ -f "$dir/docker-compose.yml" ]]; then
      compose_file="$dir/docker-compose.yml"
    elif [[ -f "$dir/compose.yml" ]]; then
      compose_file="$dir/compose.yml"
    else
      continue
    fi

    local name="$(basename "$dir")"
    echo "📥 $name"

    # Capture image digests before pull
    local before after
    before=$($runtime compose -f "$compose_file" images -q 2>/dev/null | sort)
    $runtime compose -f "$compose_file" pull --quiet 2>/dev/null
    after=$($runtime compose -f "$compose_file" images -q 2>/dev/null | sort)

    if [[ "$before" != "$after" ]]; then
      echo "  🔄 Updated, restarting..."
      $runtime compose -f "$compose_file" up -d --quiet-pull
      ((updated++)) || true
    else
      echo "  ✅ Up to date"
    fi
  done

  echo "🧹 Pruning dangling images..."
  $runtime image prune -f --filter "dangling=true" 2>/dev/null
  echo "✨ Done. $updated project(s) updated."
}

# ============================================================================
# Systemd (Linux only)
# ============================================================================
if [[ "$OSTYPE" == linux* ]]; then
  alias sc='sudo systemctl'
  alias scs='sudo systemctl status'
  alias scr='sudo systemctl restart'
  alias sce='sudo systemctl enable --now'
  alias jfl='journalctl -fu'
fi

# ============================================================================
# Network utilities
# ============================================================================
if [[ "$OSTYPE" == linux* ]]; then
  alias ports='sudo ss -tlnp'
else
  alias ports='lsof -iTCP -sTCP:LISTEN -n -P'
fi
alias myip='curl -s ifconfig.me'

# ============================================================================
# Tailscale
# ============================================================================
if command -v tailscale &>/dev/null; then
  alias ts='tailscale'
  alias tss='tailscale status'
  alias tsu='sudo tailscale up'
  alias tsd='sudo tailscale down'
  alias tssh='tailscale ssh'
  alias tsip='tailscale ip -4'
  alias tsping='tailscale ping'
  alias tsnet='tailscale status --json | jq -r ".Peer[] | \"\(.HostName)\t\(.TailscaleIPs[0])\t\(if .Online then \"connected\" else \"disconnected\" end)\"" | sort | column -t'
fi

# ============================================================================
# Jujutsu (jj)
# ============================================================================
alias j='jj'
alias js='jj st'
alias jl="jj log -r 'all()'"
alias jd='jj diff'
alias jn='jj new'
alias jui='jjui'
alias jundo='jj undo'
alias jp='jj git push'
alias jf='jj git fetch'
