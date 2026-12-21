#Requires -Version 7
<#
.SYNOPSIS
  git credential helper backed by the GitHub App (Windows counterpart of git-credential-ghapp).
.DESCRIPTION
  Opt-in, per machine:
    git config --global credential.https://github.com.useHttpPath true
    git config --global credential.https://github.com.helper '!pwsh -NoProfile -File ~/.local/bin/git-credential-ghapp.ps1'
  Any other host, owner without the App installed, or any error prints nothing, so git
  moves on to its next helper.
#>
param([Parameter(Position = 0)][string]$Action)
if ($Action -ne 'get') { return }
$h = @{}
foreach ($line in [Console]::In.ReadToEnd() -split "`n") {
  if ($line -match '^([^=]+)=(.*)$') { $h[$Matches[1]] = $Matches[2].TrimEnd("`r") }
}
if ($h['host'] -ne 'github.com' -or -not $h['path']) { return }
$owner = ($h['path'] -split '/')[0]
if (-not $owner) { return }
try {
  $tok = & (Join-Path $PSScriptRoot 'gh-app-token.ps1') $owner 2>$null
} catch { return }
if (-not $tok) { return }
"username=x-access-token"
"password=$tok"
