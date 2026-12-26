param(
    [Parameter(Mandatory,ParameterSetName='Install')][string]$Contributor,
    [Parameter(Mandatory,ParameterSetName='Install')][string]$DataDir,
    [Parameter(Mandatory,ParameterSetName='Install')][string]$OutputDir,
    [Parameter(ParameterSetName='Install')][switch]$IncludeProjectHistory,
    [Parameter(Mandatory,ParameterSetName='Remove')][switch]$Disable
)
$ErrorActionPreference = "Stop"
$link = Join-Path ([Environment]::GetFolderPath('Startup')) 'PigGame-RefreshStats.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$description = 'Pig Game local statistics. No push.'
if ((Test-Path -LiteralPath $link) -and $shortcut.Description -ne $description) { throw 'Shortcut name already in use' }
if ($Disable) {
    if (Test-Path -LiteralPath $link) { Remove-Item -LiteralPath $link }
    return
}
if ($Contributor -notmatch '^[A-Za-z0-9]+(-[A-Za-z0-9]+)*$') { throw 'Invalid contributor' }
$source = Split-Path -Parent $PSScriptRoot
$repo = (git -C $source rev-parse --path-format=absolute --git-common-dir)
if ($LASTEXITCODE -ne 0) { throw 'Missing development checkout' }
$repo = Split-Path -Parent $repo
$workspace = Split-Path -Parent $repo
$data = (Resolve-Path -LiteralPath $DataDir).Path
if (!(Test-Path -LiteralPath (Join-Path $data 'statev2.sqlite') -PathType Leaf)) { throw 'Missing T3 data' }
$outputPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
if ((Test-Path -LiteralPath $outputPath) -and (Get-ChildItem -LiteralPath $outputPath -Force) -and
    !(Test-Path -LiteralPath (Join-Path $outputPath '.pig-stats.lock'))) { throw 'Use an empty output directory' }
$python = (py -3 -c "import sys; print(sys.executable)") -replace 'python.exe$', 'pythonw.exe'
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $python)) { throw 'Python 3 unavailable' }
$homeDir = Join-Path $env:LOCALAPPDATA 'PigGame\Statistics'
$enroll = @('-3','-B','-X','utf8',(Join-Path $PSScriptRoot 'session_usage.py'),'enroll','--contributor',$Contributor,'--data-dir',$data)
if ($IncludeProjectHistory) { $enroll += '--include-project-history' }
$binding = py @enroll | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $binding.status -ne 'ready') { throw 'T3 enrollment failed. Check contributor and local T3 data.' }
$tools = Join-Path $homeDir 'tools'
$sessions = Join-Path $homeDir 'sessions'
$profiles = Join-Path $homeDir 'logs\contributors'
New-Item -ItemType Directory -Force -Path $tools, $profiles, $sessions | Out-Null
$files = 'refresh_stats.py','supervisor_sync.py','stats_roadmap.py','t3_usage.py','session_usage.py',
    'session_store.py','session_stats.py','team_config.json','contributor.py','log_session.py','session_log_validator.py','model_check.py','pricing.json','model_matrix.json'
foreach ($file in $files) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $tools
}
Copy-Item -LiteralPath (Join-Path $source "logs\contributors\$Contributor.json") -Destination $profiles
$script = Join-Path $tools 'refresh_stats.py'
$arguments = "-B -X utf8 `"$script`" --repo `"$repo`" --output `"$outputPath`" --contributor $Contributor --workspace `"$workspace`" --data-dir `"$data`" --sessions `"$sessions`""
if ($binding.since) { $arguments += " --since $($binding.since)" }
else { $arguments += " --include-project-history" }
$shortcut.TargetPath = $python
$shortcut.Arguments = "$arguments --watch `"$link`""
$shortcut.WorkingDirectory = $homeDir
$shortcut.Description = $description
$shortcut.Save()
# Let Explorer own the watcher so ending a terminal or T3 job does not terminate it.
Start-Process -FilePath (Join-Path $env:WINDIR 'explorer.exe') -ArgumentList "`"$link`"" -WindowStyle Hidden
