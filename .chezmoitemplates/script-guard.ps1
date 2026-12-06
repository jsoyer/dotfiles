# =============================================================================
# PowerShell twin of .chezmoitemplates/script-guard.sh, dot-sourced (not
# rendered) by every .ps1 script in .chezmoiscripts, after any param() block:
#
#   . '<sourceDir>/.chezmoitemplates/script-guard.ps1'; trap { Exit-DotfilesScript 1 "$_" }; Start-DotfilesGuard '<name>' $PSCommandPath
#
# (the trap must sit in the script itself: a trap only covers its own script;
# `exit` is only used inside functions, where it ends the calling script).
# Keep this file free of template delimiters (.chezmoitemplates/ is parsed).
# A terminating error (throw, -ErrorAction Stop) or `exit N` through
# Exit-DotfilesScript N becomes ONE warning line on stderr and exit 0. A failed
# run_once_/run_onchange_ script is copied to the pending dir and rerun by
# .chezmoiscripts/99-retry/run_after_retry-failed-scripts.ps1 on later applies
# until it succeeds. As in the sh guard, a script whose content minus the guard
# line already ran (run_once_: scriptState; run_onchange_: entryState of its
# target) is not run again when the guard arrives.
# A bare `exit N` (N > 0) in the script body bypasses the trap and would fail
# the apply: use `Exit-DotfilesScript N 'reason'` or `throw` instead.
# Ctrl-C is not trapped (PowerShell stops the script, the apply stops).
# Checked by scripts/test_chezmoi_scripts_nonblocking.py.
# =============================================================================
$DotfilesGuardName = 'unknown-script'
$DotfilesGuardScript = ''
$DotfilesGuardDir = Join-Path $(if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { $HOME }) 'dotfiles\pending-scripts'

# The chezmoi process running this apply: the parent of every script it runs.
function Get-DotfilesApplyId {
    try { return [string](Get-CimInstance Win32_Process -Filter "ProcessId=$PID" -ErrorAction Stop).ParentProcessId } catch { }
    try { return [string](Get-Process -Id $PID).Parent.Id } catch { }  # pwsh off Windows
    return ''
}

function Exit-DotfilesScript {
    param([int]$Code = 0, [string]$Reason = '')
    if ($Code -eq 0) {
        Remove-Item -LiteralPath (Join-Path $DotfilesGuardDir "$DotfilesGuardName.retry") -Force -ErrorAction SilentlyContinue
    } else {
        $note = 'retried on the next apply'
        if ($DotfilesGuardName -match '^run_(once|onchange)_') {
            try {
                [IO.Directory]::CreateDirectory($DotfilesGuardDir) | Out-Null
                Copy-Item -LiteralPath $DotfilesGuardScript -Destination (Join-Path $DotfilesGuardDir $DotfilesGuardName) -Force -ErrorAction Stop
                $parent = Get-DotfilesApplyId
                Set-Content -LiteralPath (Join-Path $DotfilesGuardDir "$DotfilesGuardName.apply") -Value $parent -ErrorAction Stop
            } catch { $note = "NOT recorded for retry (cannot write $DotfilesGuardDir)" }
        }
        $why = [string](($Reason -split "`r?`n") | Select-Object -First 1)
        if ($why) { $why = " ($why)" }
        [Console]::Error.WriteLine("Warning: $DotfilesGuardName failed (exit $Code)$why, $note")
    }
    exit 0
}

# DOTFILES_GUARD_DEBUG=1: say how the "already ran" lookup decided (stderr).
function Write-DotfilesGuardDebug([string]$Message) {
    if ($env:DOTFILES_GUARD_DEBUG -eq '1') { [Console]::Error.WriteLine("guard-debug: $Message") }
}

# Copy chezmoi's state file while the apply holds it open. Copy-Item opens
# with FileShare.Read, refused while chezmoi has it open for writing (Windows)
# or flock()ed (.NET on Unix locks every open): share ReadWrite on Windows
# (bbolt locks a byte past the end, the data stays readable), cp elsewhere.
function Copy-DotfilesLockedFile([string]$From, [string]$To) {
    if ([Environment]::OSVersion.Platform -ne 'Win32NT') {
        & cp $From $To
        if ($LASTEXITCODE -ne 0) { throw "cp $From failed" }
        return
    }
    $in = [IO.File]::Open($From, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $out = [IO.File]::Create($To)
        try { $in.CopyTo($out) } finally { $out.Dispose() }
    } finally { $in.Dispose() }
}

function Test-DotfilesRanBeforeGuard {
    $chezmoi = $env:CHEZMOI_EXECUTABLE
    if (-not $chezmoi -or -not (Test-Path -LiteralPath $chezmoi)) { return $false }
    # Byte-exact content without the guard line (Latin-1 maps bytes 1:1).
    $latin1 = [Text.Encoding]::GetEncoding(28591)
    $text = $latin1.GetString([IO.File]::ReadAllBytes($DotfilesGuardScript))
    $raw = $text
    $text = [regex]::Replace($text, '(?m)^\. ''[^''\r\n]*[\\/]\.chezmoitemplates[\\/]script-guard\.ps1''; [^\r\n]*(\r?\n|$)', '')
    $sha = [Security.Cryptography.SHA256]::Create()
    $hash = -join ($sha.ComputeHash($latin1.GetBytes($text)) | ForEach-Object { $_.ToString('x2') })
    # The running apply holds the state file lock: read a copy. chezmoi writes
    # the state only between scripts; the state file sits next to the config.
    if ($env:CHEZMOI_CONFIG_FILE) {
        $state = Join-Path (Split-Path -Parent $env:CHEZMOI_CONFIG_FILE) 'chezmoistate.boltdb'
    } else {
        $state = Join-Path $HOME '.config/chezmoi/chezmoistate.boltdb'
    }
    if (-not (Test-Path -LiteralPath $state)) { return $false }
    $copy = [IO.Path]::GetTempFileName()
    try {
        Copy-DotfilesLockedFile $state $copy
        if ($DotfilesGuardName -match '^run_once_') {
            $seen = & $chezmoi state get --persistent-state $copy --bucket=scriptState "--key=$hash" 2>$null
            $rc = $LASTEXITCODE
            Write-DotfilesGuardDebug "scriptState key=$hash rc=$rc value=$seen"
            return ($rc -eq 0 -and [string]$seen -ne '')
        }
        # run_onchange_: the hash chezmoi last ran for this script's target.
        if (-not $env:CHEZMOI_DEST_DIR -or -not $env:CHEZMOI_SOURCE_FILE) { return $false }
        $rel = $env:CHEZMOI_SOURCE_FILE -replace '\\', '/'
        $base = ($rel -split '/')[-1] -replace '\.tmpl$', '' -replace '^run_', '' -replace '^(once|onchange)_', '' -replace '^(before|after)_', ''
        $dir = if ($rel.Contains('/')) { $rel.Substring(0, $rel.LastIndexOf('/')) + '/' } else { '' }
        $target = ($env:CHEZMOI_DEST_DIR -replace '\\', '/').TrimEnd('/') + '/' + $dir + $base
        $entry = [string](& $chezmoi state get --persistent-state $copy --bucket=entryState "--key=$target" 2>$null)
        $rc = $LASTEXITCODE
        Write-DotfilesGuardDebug "entryState key=$target hash=$hash rc=$rc value=$entry stripped=$($raw.Length - $text.Length) of $($raw.Length) chars: $($text -replace "`r", '\r' -replace "`n", '\n')"
        return ($rc -eq 0 -and $entry.Contains("""contentsSHA256"": ""$hash"""))
    } finally {
        Remove-Item -LiteralPath $copy -Force -ErrorAction SilentlyContinue
    }
}

function Start-DotfilesGuard {
    param([string]$Name, [string]$Path)
    $script:DotfilesGuardName = $Name
    $script:DotfilesGuardScript = $Path
    $old = @((Join-Path $DotfilesGuardDir $Name), (Join-Path $DotfilesGuardDir "$Name.apply"))
    # A new run by chezmoi (not a retry) starts a fresh retry schedule.
    if ($env:DOTFILES_GUARD_RETRY -ne '1') { $old += Join-Path $DotfilesGuardDir "$Name.retry" }
    foreach ($o in $old) {
        if (Test-Path -LiteralPath $o) { Remove-Item -LiteralPath $o -Force -ErrorAction SilentlyContinue }
    }
    if ($Name -match '^run_(once|onchange)_' -and $env:DOTFILES_GUARD_RETRY -ne '1') {
        $skip = $false
        try { $skip = Test-DotfilesRanBeforeGuard } catch { Write-DotfilesGuardDebug "lookup failed: $_" }
        if ($skip) { exit 0 }
    }
}
