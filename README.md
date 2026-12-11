# Dotfiles

Set up a familiar shell, editor and terminal on a new machine with chezmoi. Start with the base profile and choose additional packages for work, home or a server.

**Theme** · Catppuccin Mocha on desktop profiles, Snazzy on servers and containers.

## Supported platforms

| Platform | Install path | Base install smoke coverage |
| --- | --- | --- |
| Ubuntu | Bash bootstrap · apt | Ubuntu 24.04 container |
| Fedora | Bash bootstrap · dnf | Fedora container |
| Fedora Atomic / Toolbox | Bash bootstrap · rpm-ostree / dnf | Unverified in install CI |
| Debian / Raspberry Pi OS | Bash bootstrap · apt | Unverified in install CI |
| Arch Linux / Omarchy on Arch | Bash bootstrap · pacman | Unverified in install CI |
| macOS | Bash bootstrap · Homebrew | Unverified in install CI |
| Windows | PowerShell bootstrap · Scoop | Unverified in install CI |

## Quick start

### Linux and macOS

From your regular user account, download the bootstrap and read it before running. It installs Git and chezmoi, then applies this repository to your home directory. Package installation may request administrator privileges.

```sh
curl -fsSLo bootstrap.sh https://raw.githubusercontent.com/jsoyer/dotfiles/main/scripts/bootstrap.sh
less bootstrap.sh
bash bootstrap.sh
```

Choose `base` at the package prompt for a minimal install. On a fresh Ubuntu or Fedora host with unattended sudo access, the smoke workflow uses this command after reviewing or checking out the same script. It skips the OS update prompt and accepts the default setup answers.

```sh
DOTFILES_PACKAGE_PROFILE=base bash bootstrap.sh --non-interactive
```

### Windows

Open PowerShell 5.1 or later as your regular user. Download the script, inspect it, then unblock the reviewed file and run it.

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/jsoyer/dotfiles/main/scripts/bootstrap.ps1 -OutFile bootstrap.ps1
Get-Content .\bootstrap.ps1 | Out-Host -Paging
Unblock-File .\bootstrap.ps1
.\bootstrap.ps1 -PackageProfile base
```

## Profiles and secrets

- **Machine configuration** — `machine_profile` selects templates for the operating system and machine role. On an unfamiliar host, init can ask you to choose a role.
- **Package selection** — `package_profile` selects `base`, `personal`, `professional` or `server`. Shared AI skills are opt-in. The default is `install_aictx = false`, and the base profile keeps them off. [Profile guide](docs/ONBOARDING.md) · [Package layers](docs/PACKAGE_LAYERS.md)
- **Secrets** — 1Password is optional for base setup. Without credentials, SSH uses a minimal configuration and GPG key import is skipped. Secret-dependent generators preserve existing files or skip writing them when inputs are unavailable. [Secrets guide](docs/SECRETS.md)

## Updates and fleet

Run `chezmoi-autoupdate` to bring managed files up to date. For a system and package upgrade, run `sysup`. The older `cmupgrade` command delegates to it. [Maintenance guide](docs/MAINTENANCE.md)

For multiple machines, `fleet` uses an inventory to select hosts, check their status and coordinate updates. A standalone install needs no fleet enrollment. [Fleet guide](docs/FLEET.md)

## Where to go next

| Task | Guide |
| --- | --- |
| Preview changes or install manually | [Reference guide](docs/REFERENCE.md) |
| Look up a daily command | [Quick reference](docs/QUICKREF.md) · [Script catalog](dot_local/bin/README.md) |
| Understand what runs during apply | [Architecture](docs/ARCHITECTURE.md) · [Lifecycle scripts](docs/CHEZMOISCRIPTS.md) |
| Browse all guides | [Documentation index](docs/README.md) |

## License

Feel free to use and modify these personal customizations. Bundled third-party projects retain their own licenses.
