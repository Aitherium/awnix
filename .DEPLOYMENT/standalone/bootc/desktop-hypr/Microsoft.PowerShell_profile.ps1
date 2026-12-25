# Microsoft.PowerShell_profile.ps1 — Native awsh, awdk (adk), awnode, awdesk & aw* stack parity in pwsh.
# Synced automatically by awnix-fleet-checkin and baked into /etc/skel/.config/powershell/.

$localBin = Join-Path $HOME ".local/bin"
if ((Test-Path $localBin) -and (-not (($env:PATH -split [IO.Path]::PathSeparator) -contains $localBin))) {
    $env:PATH = "$localBin$([IO.Path]::PathSeparator)$env:PATH"
}

# Load per-user AitherOS daemon ports (AWNIX_AGENT_PORT, AWNIX_HARNESS_PORT, AWNIX_HUB_PORT, AWNIX_MODEL_PORT)
if (-not $env:AWNIX_AGENT_PORT -and (Test-Path "/usr/lib/systemd/user-environment-generators/60-awnix-ports")) {
    try {
        foreach ($line in (& /usr/lib/systemd/user-environment-generators/60-awnix-ports 2>$null)) {
            if ($line -match '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
                [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process')
            }
        }
    } catch {}
}

# Unified `aw` shell dispatcher: `aw` launches awsh; `aw <brick> [args]` dispatches aw<brick> or adk <brick>.
function aw {
    param(
        [Parameter(Position = 0)]
        [string]$Sub,
        [Parameter(ValueFromRemainingArguments = $true)]
        [string[]]$Rest
    )
    if ([string]::IsNullOrWhiteSpace($Sub)) {
        & awsh
        return
    }
    $brick = "aw$Sub"
    if (Get-Command $brick -ErrorAction SilentlyContinue) {
        & $brick @Rest
    } elseif ($Sub.StartsWith("aw") -and (Get-Command $Sub -ErrorAction SilentlyContinue)) {
        & $Sub @Rest
    } else {
        & adk $Sub @Rest
    }
}

# Native tab completion across the AitherOS CLI surface
$_awCompleters = @{
    'aw'         = @('sh','dk','node','desk','m','git','rise','find','focus','decide','prism','voice','vision','predict','router','storage','settings','pack','seal','run','dive','kno','graph','relay','share','toll','tunnel','brain','browse','delphi','embed','flow','mine','reason','recurse','repl','research','screen','wall','beam','cast','ask','doctor','status')
    'awsh'       = @('doctor','status','login','logout','version','--help','--base-url','--model','--offline')
    'adk'        = @('run','chat','shell','harness','agent','agents','pack','skills','tools','mcp','bricks','doctor','status','mesh','node','models','voice','vision','memory','graph','decide','login','link','setup','onboard','start')
    'awnode'     = @('start','status','connect','login','setup','mcp','sandbox','mcp-config','hub','ext','deploy','service','presence','doctor')
    'awdesk'     = @('status','health','open','show','app','overlay','decisions','cards','fleet','speak','start','--background','--help')
    'awnix'      = @('status','update','component','awsh','doctor','calm','security')
    'awnix-calm' = @('status','daemon','toggle','on','off','pause','resume','--waybar','--json','--self-test')
}

foreach ($entry in $_awCompleters.GetEnumerator()) {
    $words = $entry.Value
    Register-ArgumentCompleter -Native -CommandName $entry.Key -ScriptBlock {
        param($wordToComplete, $commandAst, $cursorPosition)
        $words | Where-Object { $_ -like "$wordToComplete*" } | ForEach-Object {
            [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)
        }
    }.GetNewClosure()
}
Remove-Variable _awCompleters -ErrorAction SilentlyContinue
