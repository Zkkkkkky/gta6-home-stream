[CmdletBinding()]
param([switch]$Remove, [switch]$Check, [string]$Pythonw, [string]$ExpectedAddress)
$ErrorActionPreference = 'Stop'
$name = 'GTA6-Home-Update-TCP'
$group = 'GTA6-Home-Updates'
$scope = '192.168.1.0/24'
$port = 48152
if (!$Pythonw) { $Pythonw = (Get-Command pythonw.exe -ErrorAction Stop).Source }
$program = (Get-Item -LiteralPath $Pythonw).FullName
if ([IO.Path]::GetFileName($program) -ne 'pythonw.exe') { throw 'Expected pythonw.exe.' }
$existing = Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
if ($existing -and ($existing.Group -ne $group -or
    ($existing | Get-NetFirewallApplicationFilter).Program -ne $program)) {
    throw 'Rule name already in use by a different application.'
}
if ($Remove) {
    if ($existing) { Remove-NetFirewallRule -Name $name }
    return
}
$lan = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -like '192.168.1.*' -and $_.PrefixLength -eq 24 -and
    $_.AddressState -eq 'Preferred' -and
    (Get-NetAdapter -Physical -InterfaceIndex $_.InterfaceIndex -ErrorAction SilentlyContinue)
})
if ($lan.Count -ne 1 -or ($ExpectedAddress -and $ExpectedAddress -ne $lan[0].IPAddress)) {
    throw 'The home address must be on one physical interface.'
}
if (!$Check -and !$existing) {
    $rule = @{
        Name=$name; DisplayName='GTA6 Home - LAN application updates'; Group=$group
        Program=$program; InterfaceAlias=$lan[0].InterfaceAlias
        LocalAddress=$scope; RemoteAddress=$scope; LocalPort=$port; Protocol='TCP'
        Profile='Any'; Direction='Inbound'; Enabled='True'; Action='Allow'; EdgeTraversalPolicy='Block'
    }
    New-NetFirewallRule @rule | Out-Null
}
$active = Get-NetFirewallRule -Name $name -PolicyStore ActiveStore
$address = $active | Get-NetFirewallAddressFilter
$ports = $active | Get-NetFirewallPortFilter
$allowed = @('192.168.1.0/255.255.255.0', $scope)
if ($active.Enabled -ne 'True' -or $active.Direction -ne 'Inbound' -or $active.Action -ne 'Allow' -or
    ($active | Get-NetFirewallApplicationFilter).Program -ne $program -or
    (($active | Get-NetFirewallInterfaceFilter).InterfaceAlias -join ',') -ne $lan[0].InterfaceAlias -or
    ($address.LocalAddress -join ',') -notin $allowed -or ($address.RemoteAddress -join ',') -notin $allowed -or
    $ports.Protocol -ne 'TCP' -or ($ports.LocalPort -join ',') -ne "$port") {
    throw 'The dedicated update rule is not scoped to the home LAN.'
}
Write-Output "Update rule verified on $($lan[0].IPAddress) TCP $port"
