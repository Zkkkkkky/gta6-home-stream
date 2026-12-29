# Synthetic launch scenarios. No real buttons, focus changes or game launches.
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\Start-Vodka.ps1') -DryRun
$script:checks = 0
function Assert-Result([bool]$Condition, [string]$Description) {
    if (!$Condition) { throw "Failed: $Description" }
    $script:checks++
}

$self = (Get-Process -Id $PID).Path
$leaf = Split-Path $self -Leaf
Assert-Result ([bool](Find-RunningApp $self)) 'exact running application'
Assert-Result ([bool](Find-RunningApp $leaf)) 'filename-only match'
Assert-Result (!(Find-RunningApp (Join-Path $env:TEMP $leaf))) 'reject same name in a different directory'

# Prepare the child environment only, without launching any programs.
$portableDir = Join-Path ([IO.Path]::GetTempPath()) ('HomeStream-' + [guid]::NewGuid().ToString('N'))
$marker = Join-Path $portableDir 'tequila-portable.txt'
$shortcut = Join-Path $portableDir '启动龙舌兰.cmd'
[void][IO.Directory]::CreateDirectory($portableDir)
try {
    $profileData = [pscustomobject]@{
        Launcher = Join-Path $portableDir 'tequila-launcher.exe'
        WorkingDirectory = $portableDir
        Arguments = '--play'
    }
    $before = $env:LARP_DATA_DIR
    Assert-Result (!(New-PortableTequilaStartInfo $profileData)) 'ordinary launcher uses its own defaults'
    [IO.File]::WriteAllText($marker, '')
    [IO.File]::WriteAllText($shortcut, '')
    $info = New-PortableTequilaStartInfo $profileData
    Assert-Result ($info.FileName -eq $profileData.Launcher -and $info.Arguments -eq '--play') 'Tequila uses the selected launcher'
    Assert-Result ($info.EnvironmentVariables['LARP_DATA_DIR'] -eq (Join-Path $portableDir 'data') -and
        $info.EnvironmentVariables['LARP_GAME_LANGUAGE'] -eq 'zh-CN') 'portable data and language'
    Assert-Result ($info.EnvironmentVariables['LARP_CACHE_DIR'] -eq (Join-Path $portableDir 'cache') -and
        $info.EnvironmentVariables['TEMP'] -eq (Join-Path $portableDir 'temp') -and
        $info.EnvironmentVariables['WEBVIEW2_USER_DATA_FOLDER'] -eq (Join-Path $portableDir 'webview')) 'portable cache, temp and webview'
    $profileData.Launcher = Join-Path $portableDir 'vodka-launcher.exe'
    Assert-Result (!(New-PortableTequilaStartInfo $profileData) -and $env:LARP_DATA_DIR -eq $before) 'other launchers unaffected'
} finally {
    [IO.File]::Delete($shortcut)
    [IO.File]::Delete($marker)
    [IO.Directory]::Delete($portableDir)
}

$fixture = [IO.Path]::GetTempFileName()
try {
    $settings = @{
        launcherPath = $self
        arguments = '--preset "custom name"'
        gameProcess = '.\another-game.exe'
        workingDirectory = ''
    }
    $settings | ConvertTo-Json | Set-Content -LiteralPath $fixture -Encoding UTF8
    $cfg = Read-LaunchConfig $fixture
    Assert-Result ($cfg.Launcher -eq $self -and $cfg.Mode -eq 'focusOnly') 'replacement launcher defaults to manual'
    Assert-Result ($cfg.WorkingDirectory -eq (Split-Path $self -Parent)) 'launcher-relative working directory'
    Assert-Result ($cfg.Game -eq (Join-Path $cfg.WorkingDirectory 'another-game.exe')) 'relative game path'
    Assert-Result ($cfg.Arguments -eq $settings.arguments) 'quoted arguments preserved'

    $settings.activation = 'invokeButton'
    $settings.gameProcess = 'other.exe'
    $settings.workingDirectory = $env:TEMP
    $settings | ConvertTo-Json | Set-Content -LiteralPath $fixture -Encoding UTF8
    $blocked = $false
    try { Read-LaunchConfig $fixture | Out-Null } catch { $blocked = $_.Exception.Message -like '*buttonId*' }
    Assert-Result $blocked 'reject missing button allowlist'
    $settings.buttonId = 'play'
    $settings.buttonNames = @('Play')
    $settings.waitSeconds = 1
    $settings | ConvertTo-Json | Set-Content -LiteralPath $fixture -Encoding UTF8
    $cfg = Read-LaunchConfig $fixture
    Assert-Result ($cfg.Game -eq 'other.exe' -and $cfg.WorkingDirectory -eq $env:TEMP) 'replacement workdir and filename match'
} finally {
    Remove-Item -LiteralPath $fixture -Force
}

# Shadow all side-effecting functions before testing live-mode branches.
function Write-LaunchLog([string]$Message) { $state.log += $Message }
function Start-LauncherProcess($Config) {
    $state.starts++
    $state.launcher = $launcherStub
    if ($state.automatic) { $state.game = $gameStub }
}
function Find-RunningApp([string]$Executable) {
    if ($Executable -eq $cfg.Launcher) { return $state.launcher }
    if ($Executable -eq $cfg.Game) { return $state.game }
    throw 'Unexpected process query.'
}
function Show-LaunchWindow($App) { $state.focus += $App.Id }
function Find-PlayButton($Launcher, $Config) {
    if (!$state.buttonEnabled) { return }
    $button = [pscustomobject]@{}
    $button | Add-Member -MemberType ScriptMethod -Name Invoke -Value {
        $state.clicks++
        $state.game = $gameStub
    }
    return $button
}
function New-LaunchScenario {
    return @{
        launcher = $null; game = $null; starts = 0; clicks = 0
        focus = @(); log = @(); automatic = $false; buttonEnabled = $true
    }
}
$launcherStub = [pscustomobject]@{ Id = 1; MainWindowHandle = 123 }
$gameStub = [pscustomobject]@{ Id = 2; MainWindowHandle = 456 }

$state = New-LaunchScenario
$state.launcher = $launcherStub
Invoke-LaunchRequest $cfg
Assert-Result (!$state.clicks -and !$state.starts -and !$state.focus) 'dry run never acts'

$DryRun = $false
$state = New-LaunchScenario
$state.game = $gameStub
Invoke-LaunchRequest $cfg
Assert-Result (!$state.clicks -and !$state.starts -and $state.focus[0] -eq 2) 'reconnect only focuses game'

$state = New-LaunchScenario
$state.launcher = $launcherStub
Invoke-LaunchRequest $cfg
Assert-Result ($state.clicks -eq 1 -and !$state.starts -and $state.focus[-1] -eq 2) 'one click on existing launcher'

$state = New-LaunchScenario
$state.launcher = $launcherStub
$state.buttonEnabled = $false
Invoke-LaunchRequest $cfg
Assert-Result (!$state.clicks -and !$state.starts -and $state.log[-1] -like '*Use Play*') 'manual fallback'

$state = New-LaunchScenario
$state.automatic = $true
Invoke-LaunchRequest $cfg
Assert-Result ($state.starts -eq 1 -and !$state.clicks -and $state.focus[-1] -eq 2) 'automatic startup avoids duplicate click'

$cfg.Mode = 'focusOnly'
$state = New-LaunchScenario
$state.launcher = $launcherStub
Invoke-LaunchRequest $cfg
Assert-Result (!$state.starts -and !$state.clicks -and $state.focus[-1] -eq 1) 'manual launcher activation'

$cfg.Mode = 'commandLine'
$state = New-LaunchScenario
$state.launcher = $launcherStub
$state.automatic = $true
Invoke-LaunchRequest $cfg
Assert-Result ($state.starts -eq 1 -and !$state.clicks -and $state.focus[-1] -eq 2) 'command-line activation'
Write-Host "Launch tests passed ($script:checks assertions)."
