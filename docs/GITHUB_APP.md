# GitHub App access (`gh-app-token`)

Short-lived GitHub access for containers and servers without `gh auth login`.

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
| `gh-app [-R owner/repo] <gh args>` | Runs `gh` with the token of the repository owner. |
| `git-credential-ghapp` | git credential helper: picks the token of the repository owner. Prints nothing for other hosts or owners, so git falls through to its next helper. |

Both scripts are deployed by chezmoi on **containers and servers only** (`package_profile`
`server`, or a machine profile ending in `-server` / `-container`); clients keep the regular
`gh auth login`. Nothing enables them: they stay inert until a machine opts in.

## Setup

1. Create the App (GitHub → Settings → Developer settings → GitHub Apps): permissions
   Contents, Pull requests and Issues read/write, Metadata read-only; no webhook; installable
   on any account (an organisation cannot install an App owned by a personal account
   otherwise). Generate a private key.
2. Install it on each owner (a personal account, an organisation: needs an organisation
   owner) and pick the repositories. A repository outside that list stays unreachable.
3. Store the App ID and the key in the 1Password `Infra` vault. GitHub accepts several
   private keys per App: use one per machine so one compromised host can be revoked alone.
4. On a machine, provide the App ID (the `GH_APP_ID` environment variable, or a one-line
   `~/.config/gh-app/app-id` file, which non-interactive agent shells find without any
   profile) and the key as `~/.config/gh-app/key.pem` (mode 0600). On a CT or server profile
   the managed `~/.gitconfig` already chains `git-credential-ghapp` before `gh auth
   git-credential` (the helper prints nothing, and git falls through to `gh`, when no App
   is configured), so there is nothing to opt into. Do not run `git config --global
   credential...` on such a machine: it edits a chezmoi-managed file and `chezmoi-autoupdate`
   then reports a target conflict. Check it:

```bash
gh-app-token <owner> | cut -c1-4        # ghs_
git ls-remote https://github.com/<owner>/<repo> HEAD
```

On a profile that does not get the managed helper (a client, a laptop), the regular `gh auth
login` stays the way to authenticate git.

For `gh` itself, use the `gh-app` wrapper: it picks the owner from `-R owner/repo`, else from
the `origin` remote, and gives the token to that one command only (never exported, so the
keyring login stays authoritative: `scripts/test_github_token_guard.py`):

```bash
gh-app pr create --fill
gh-app -R <owner>/<repo> issue list
```

Commits keep the author from `user.name` / `user.email`. Pull requests and issues created
through `gh` appear as `<app-name>[bot]`.

## Notes

- A token covers a single owner: the helper asks for one per repository owner.
- The private key is a plaintext secret on disk, like the files `secret-read` generates:
  mode 0600, never committed, one key per machine.
