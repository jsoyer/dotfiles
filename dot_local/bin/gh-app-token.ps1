#Requires -Version 7
<#
.SYNOPSIS
  Print a short-lived GitHub App installation token for one owner (Windows counterpart of gh-app-token).
.DESCRIPTION
  gh-app-token.ps1 <owner>   token valid ~1 h (cached, refreshed 5 min before expiry)
  gh-app-token.ps1 -PrintJwt App JWT only (diagnostic, no network)
  Environment: GH_APP_ID (required), GH_APP_KEY_FILE (default ~/.config/gh-app/key.pem).
  Needs PowerShell 7+ (RSA.ImportFromPem is not available in Windows PowerShell 5.1).
  The token is only written to ~/.cache/gh-app-token/<owner>.json. Never commit it.
#>
[CmdletBinding()]
param(
  [Parameter(Position = 0)][string]$Owner,
  [switch]$PrintJwt
)
$ErrorActionPreference = 'Stop'

function ConvertTo-B64Url([byte[]]$Bytes) {
  [Convert]::ToBase64String($Bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

$home_ = [Environment]::GetFolderPath('UserProfile')
if (-not $env:GH_APP_ID) { throw 'GH_APP_ID is not set' }
$keyFile = if ($env:GH_APP_KEY_FILE) { $env:GH_APP_KEY_FILE } else { Join-Path $home_ '.config/gh-app/key.pem' }
if (-not (Test-Path -LiteralPath $keyFile)) { throw "private key not readable: $keyFile" }

function New-AppJwt {
  $now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
  $enc = [Text.Encoding]::UTF8
  $header = ConvertTo-B64Url $enc.GetBytes('{"alg":"RS256","typ":"JWT"}')
  $payload = ConvertTo-B64Url $enc.GetBytes(('{{"iat":{0},"exp":{1},"iss":"{2}"}}' -f ($now - 60), ($now + 540), $env:GH_APP_ID))
  $rsa = [Security.Cryptography.RSA]::Create()
  $rsa.ImportFromPem((Get-Content -LiteralPath $keyFile -Raw))
  $sig = $rsa.SignData(
    $enc.GetBytes("$header.$payload"),
    [Security.Cryptography.HashAlgorithmName]::SHA256,
    [Security.Cryptography.RSASignaturePadding]::Pkcs1)
  "$header.$payload.$(ConvertTo-B64Url $sig)"
}

if ($PrintJwt) { New-AppJwt; return }
if (-not $Owner) { throw 'usage: gh-app-token.ps1 <owner>' }
if ($Owner -notmatch '^[A-Za-z0-9._-]+$') { throw "invalid owner: $Owner" }

$cacheDir = Join-Path $home_ '.cache/gh-app-token'
$cache = Join-Path $cacheDir "$Owner.json"
New-Item -ItemType Directory -Force -Path $cacheDir | Out-Null

if (Test-Path -LiteralPath $cache) {
  try {
    $c = Get-Content -LiteralPath $cache -Raw | ConvertFrom-Json
    if (($c.expires - [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) -gt 300) { $c.token; return }
  } catch { }
}

$jwt = New-AppJwt
$headers = @{
  Authorization          = "Bearer $jwt"
  Accept                 = 'application/vnd.github+json'
  'X-GitHub-Api-Version' = '2022-11-28'
}
$installs = Invoke-RestMethod -Headers $headers -Uri 'https://api.github.com/app/installations'
$inst = $installs | Where-Object { $_.account.login -ieq $Owner } | Select-Object -First 1
if (-not $inst) { throw "the App is not installed on '$Owner'" }
$resp = Invoke-RestMethod -Method Post -Headers $headers -Uri "https://api.github.com/app/installations/$($inst.id)/access_tokens"
$expires = [DateTimeOffset]::Parse($resp.expires_at).ToUnixTimeSeconds()
@{ token = $resp.token; expires = $expires } | ConvertTo-Json | Set-Content -LiteralPath $cache
$resp.token
