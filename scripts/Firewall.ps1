#Requires -RunAsAdministrator
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$program = Join-Path $env:LOCALAPPDATA 'GTA6Home\Sunshine\sunshine.exe'
$group = 'GTA6-Home-Stream'
$scope = '192.168.1.0/24'
$lan = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -like '192.168.1.*' -and $_.PrefixLength -eq 24 -and
    $_.AddressState -eq 'Preferred' -and
    (Get-NetAdapter -Physical -InterfaceIndex $_.InterfaceIndex -ErrorAction SilentlyContinue)
})
if (!$Remove) {
    if ($lan.Count -ne 1) { throw 'Expected a single physical adapter on the home subnet.' }
    if (!(Test-Path -LiteralPath $program -PathType Leaf)) { throw 'Sunshine is not installed.' }
    if (Get-Process -Name sunshine -ErrorAction SilentlyContinue | Where-Object Path -eq $program) {
        throw 'Stop this Sunshine instance before changing the firewall.'
    }
}
if (Get-NetFirewallRule -Group 'GTA6-Remote-Stream' -ErrorAction SilentlyContinue) {
    & (Join-Path $PSScriptRoot 'Remote-Stream.ps1') -Mode Disable
}
Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue | Where-Object {
    ($_ | Get-NetFirewallApplicationFilter).Program -eq $program
} | Remove-NetFirewallRule
if ($Remove) {
    & (Join-Path $PSScriptRoot 'UpdateFirewall.ps1') -Remove
    return
}
$common = @{
    Group=$group; Direction='Inbound'; Program=$program; Profile='Any'; Enabled='True'
}
# Explicitly reject other IPv4 subnets, even if a generic rule already permits this app.
New-NetFirewallRule @common -Name 'GTA6-Home-Deny-External' -DisplayName 'GTA6 Home - exclude external networks' `
    -Action Block -RemoteAddress '0.0.0.0-126.255.255.255','128.0.0.0-192.168.0.255','192.168.2.0-255.255.255.255' | Out-Null
New-NetFirewallRule @common -Name 'GTA6-Home-Local-UI' -DisplayName 'GTA6 Home - local admin only' `
    -Action Block -Protocol TCP -LocalPort 47990 -RemoteAddress $scope | Out-Null
$local = @{ Action='Allow'; InterfaceAlias=$lan[0].InterfaceAlias; LocalAddress=$scope; RemoteAddress=$scope }
New-NetFirewallRule @common @local -Name 'GTA6-Home-TCP' -DisplayName 'GTA6 Home - LAN TCP' `
    -Protocol TCP -LocalPort 47984,47989,48010 | Out-Null
New-NetFirewallRule @common @local -Name 'GTA6-Home-UDP' -DisplayName 'GTA6 Home - LAN UDP' `
    -Protocol UDP -LocalPort 47998,47999,48000,48002,48010 | Out-Null
Get-NetFirewallRule -Group $group | Select-Object Name,Action,Enabled
