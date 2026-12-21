# GitHub App access (`gh-app-token`)

Short-lived GitHub access for every machine (laptops, PCs, containers) without `gh auth login`.

## Why

Each `gh auth login` creates an OAuth token of the "GitHub CLI" application. GitHub keeps at
most 10 per user and scope set and silently revokes the oldest, so on a large fleet some
machines end up with a token that `gh auth status` still lists but GitHub rejects (HTTP 401).

A GitHub App is not subject to that cap: one App is installed on every account that needs
it, and each machine mints its own installation tokens (valid 1 hour) from the App private
key. The remaining limit is the API quota of the installation (5,000 requests per hour, more
for large organisations). `git clone` and `git push` do not use it.

## Tools

| Script | Role |
|---|---|
| `gh-app-token <owner>` | Prints an installation token for `<owner>` (cached, refreshed 5 minutes before expiry). `--print-jwt` prints the App JWT only. |
| `git-credential-ghapp` | git credential helper: picks the token of the repository owner. Prints nothing for other hosts or owners, so git falls through to its next helper. |

Windows uses the `.ps1` counterparts (PowerShell 7+, `RSA.ImportFromPem` is missing from
Windows PowerShell 5.1). Both pairs are installed by chezmoi but **nothing enables them**:
they are inert until a machine opts in.

## Setup

1. Create the App (GitHub → Settings → Developer settings → GitHub Apps): permissions
   Contents, Pull requests and Issues read/write, Metadata read-only; no webhook; installable
   on any account (an organisation cannot install an App owned by a personal account
   otherwise). Generate a private key.
2. Install it on each owner (a personal account, an organisation: needs an organisation
   owner) and pick the repositories. A repository outside that list stays unreachable.
3. Store the App ID and the key in the 1Password `Infra` vault. GitHub accepts several
   private keys per App: use one per machine so a lost laptop can be revoked alone.
4. On a machine, provide `GH_APP_ID` in the environment and the key as
   `~/.config/gh-app/key.pem` (mode 0600), then opt in:

```bash
git config --global credential.https://github.com.useHttpPath true
git config --global credential.https://github.com.helper '!git-credential-ghapp'
gh-app-token <owner> | cut -c1-4        # ghs_
git ls-remote https://github.com/<owner>/<repo> HEAD
```

On Windows the helper is `'!pwsh -NoProfile -File ~/.local/bin/git-credential-ghapp.ps1'`.

For `gh` itself, use the token per command and never export it, so the keyring login stays
authoritative (`scripts/test_github_token_guard.py`):

```bash
GH_TOKEN="$(gh-app-token <owner>)" gh pr create ...
```

Commits keep the author from `user.name` / `user.email`. Pull requests and issues created
through `gh` appear as `<app-name>[bot]`.

## Notes

- A token covers a single owner: the helper asks for one per repository owner.
- The private key is a plaintext secret on disk, like the files `secret-read` generates:
  mode 0600, never committed, one key per machine.
- The Windows scripts are not covered by CI (no PowerShell in the Ubuntu runner).
