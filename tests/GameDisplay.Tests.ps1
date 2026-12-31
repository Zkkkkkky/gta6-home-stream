# Offline tests. Never move an actual window or start a game.
param([switch]$MockOnly)
$ErrorActionPreference='Stop'
$base=Split-Path $PSScriptRoot -Parent
. (Join-Path $base 'scripts\Check-GameDisplay.ps1')
$source=[IO.File]::ReadAllText((Join-Path $base 'scripts\GameDisplay.cs'))
Add-Type -TypeDefinition ($source + @'

public sealed class FakeDisplayLookup {
    public string Current;
    public int Calls;
    public Func<bool> Check(HomeStream.GameDisplay screen) {
        return screen.PresentCheck(delegate(string path) {
            Calls++;
            if (Current == null || path != "vdd-fixture") throw new InvalidOperationException();
            return new HomeStream.GameDisplay { Name = Current };
        });
    }
}
'@)
Add-Type -Path (Join-Path $base 'scripts\DisplayProbe.cs')
$script:checks=0
function Assert-Display($value,$message){
    if(!$value){throw "Display validation: $message"}
    $script:checks++
}
$p=[HomeStream.GameDisplay]::new()
$p.Name='\\.\DISPLAY1'
$p.Path='physical'
$p.Primary=$true
$p.X=0; $p.Y=0; $p.Width=3840; $p.Height=2160
$v=[HomeStream.GameDisplay]::new()
$v.Name='\\.\DISPLAY3'
$v.Path='vdd-fixture'
$v.Hardware='ROOT\MTTVDD'
$v.Adapter='Virtual Display Driver'
$v.X=-3840; $v.Y=0; $v.Width=3840; $v.Height=2160
$all=[HomeStream.GameDisplay[]]@($p,$v)
Assert-Display ([HomeStream.GameDisplay]::Select($all,'VDD-Fixture') -eq $v) 'separate negative origin'
if (!$MockOnly) {
    Assert-Display (!$v.Covers([IntPtr]::Zero)) 'missing window'
    Assert-Display (!$v.PresentCheck().Invoke()) 'fixture missing'
}
Assert-Display (!$v.Place([IntPtr]::Zero,100,$true)) 'unowned window'
$lookup=[FakeDisplayLookup]::new()
foreach ($missing in @($null,$p.Name)) {
    $lookup.Current=$v.Name
    $guard=$lookup.Check($v)
    Assert-Display ($guard.Invoke()) 'fresh session accepts original output'
    $lookup.Current=$missing
    Assert-Display (!$guard.Invoke()) 'missing or reassigned output ends session'
    $before=$lookup.Calls
    $lookup.Current=$v.Name
    Assert-Display (!$guard.Invoke() -and $lookup.Calls -eq $before) 'reappearing output cannot resume this session'
}
Assert-Display (![HomeStream.GameDisplay]::Select($all,'physical')) 'no fallback to physical'
Assert-Display (![HomeStream.GameDisplay]::Select(@($v),$v.Path)) 'no primary found'
Assert-Display (![HomeStream.GameDisplay]::Select(@($v,$v,$p),$v.Path)) 'duplicate identity'
foreach ($change in @(@('Primary',$true),@('X',-3839),@('Name',$p.Name),@('Hardware','PCI\123'),@('Adapter','GameViewer Virtual Display Adapter'),@('Height',0))){
    $key=$change[0];$old=$v.$key
    $v.$key=$change[1]
    Assert-Display (![HomeStream.GameDisplay]::Select($all,$v.Path)) "unsafe $key"
    $v.$key=$old
}
$v.X=3840
Assert-Display ([HomeStream.GameDisplay]::Select($all,$v.Path) -eq $v) 'positive origin'
$previous=$env:LOCALAPPDATA
try {
    $env:LOCALAPPDATA=Join-Path $PSScriptRoot 'nonexistent-fixture'
    Assert-Display ($null -eq (Get-GameDisplay)) 'unconfigured installation'
    $errorSeen=$false
    try { Get-GameDisplay -Required } catch { $errorSeen=$true }
    Assert-Display $errorSeen 'required binding missing'
} finally { $env:LOCALAPPDATA=$previous }
Write-Output "Dedicated display checks passed: $script:checks"
