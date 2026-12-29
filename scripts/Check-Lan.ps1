$ErrorActionPreference = 'Stop'
$program = Join-Path $env:LOCALAPPDATA 'GTA6Home\Sunshine\sunshine.exe'
$rules = @(Get-NetFirewallRule -Group 'GTA6-Home-Stream' -PolicyStore ActiveStore |
    Where-Object { $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' })
if ($rules.Count -ne 4) { throw 'Unexpected rule count.' }
$adapter = @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up' |
    Where-Object { Get-NetIPAddress -InterfaceIndex $_.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -like '192.168.1.*' -and $_.PrefixLength -eq 24 -and $_.AddressState -eq 'Preferred' } })
if ($adapter.Count -ne 1) { throw 'Home adapter not found.' }
foreach ($rule in $rules) {
    if (($rule | Get-NetFirewallApplicationFilter).Program -ne $program) { throw 'Wrong program.' }
    if ($rule.Name -in @('GTA6-Home-TCP','GTA6-Home-UDP')) {
        $addr = $rule | Get-NetFirewallAddressFilter
        if ($rule.Action -ne 'Allow' -or
            ($rule | Get-NetFirewallInterfaceFilter).InterfaceAlias -notcontains $adapter[0].Name -or
            ($addr.RemoteAddress -join ',') -notin @('192.168.1.0/255.255.255.0','192.168.1.0/24')) {
            throw 'Scope mismatch.'
        }
    } elseif ($rule.Action -ne 'Block') { throw 'Missing external block.' }
}
$profile = (Get-NetConnectionProfile -InterfaceIndex $adapter[0].ifIndex).NetworkCategory
if ($profile -eq 'DomainAuthenticated') { $profile = 'Domain' }
if ((Get-NetFirewallProfile -Name $profile -PolicyStore ActiveStore).Enabled -ne 'True') {
    throw 'Windows Firewall disabled.'
}
