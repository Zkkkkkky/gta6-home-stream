# No network or firewall changes. Dot-sourcing defines only the policy functions.
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\Remote-Stream.ps1')
$script:checks = 0
function Assert-RemoteTest($Pass, $Text) {
    if (!$Pass) { throw "Failed: $Text" }
    $script:checks++
}
$pc = '100.109.12.34'
$phone = '100.81.12.77'
$selfID = 'n12345678CNTRL'
$peerID = 'n87654321CNTRL'
$data = [pscustomobject]@{
    BackendState = 'Running'; TUN=$true; HaveNodeKey=$true; TailscaleIPs=@($pc)
    Self = [pscustomobject]@{Online=$true; InNetworkMap=$true; ID=$selfID; UserID=10; TailscaleIPs=@($pc)}
    Peer = [pscustomobject]@{
        mobile = [pscustomobject]@{Online=$false; InNetworkMap=$true; ID=$peerID; UserID=10
                         TailscaleIPs=@($phone); OS='android'; Expired=$false; ShareeNode=$false}
    }
}
function Confirm-Fixture {
    try { Assert-StreamPeer $data $pc $phone $selfID $peerID; return $true }
    catch { return $false }
}
Assert-RemoteTest (Confirm-Fixture) 'preselect offline authorized device'
foreach ($field in 'Expired','ShareeNode') {
    $data.Peer.mobile.$field = $true
    Assert-RemoteTest (!(Confirm-Fixture)) $field
    $data.Peer.mobile.$field = $false
}
$data.Peer.mobile.UserID = 11
Assert-RemoteTest (!(Confirm-Fixture)) 'cross account'
$data.Peer.mobile.UserID = 10
$data.Peer.mobile.ID = 'n88888888CNTRL'
Assert-RemoteTest (!(Confirm-Fixture)) 'peer identifier changed'
$data.Peer.mobile.ID = $peerID
$data.Peer.mobile.OS = 'windows'
Assert-RemoteTest (!(Confirm-Fixture)) 'non-Android peer'
foreach ($address in '100.64.0.1','100.127.255.254','100.95.2.0','100.95.255.255') {
    Assert-RemoteTest (Test-StreamAddress $address) $address
}
foreach ($address in '192.168.1.1','127.0.0.1','8.8.8.8','100.63.255.255','100.128.0.0','100.100.100.100',
         '100.100.0.15','100.115.93.1','100.101.102.103','100.64.0.0','100.127.255.255','100.82.04.1',
         '100.90.1.1:47984','100.82.1.1/24','::ffff:100.81.12.77','not-an-ip') {
    Assert-RemoteTest (!(Test-StreamAddress $address)) $address
}
Assert-RemoteTest (((Get-ExternalAddresses) -join ',') -eq '0.0.0.0-126.255.255.255,128.0.0.0-192.168.0.255,192.168.2.0-255.255.255.255') 'restore baseline'
Assert-RemoteTest (((Get-ExternalAddresses $phone) -join ',') -eq '0.0.0.0-100.81.12.76,100.81.12.78-126.255.255.255,128.0.0.0-192.168.0.255,192.168.2.0-255.255.255.255') 'single address only'
Assert-RemoteTest (((Get-OtherAddresses '100.80.0.0') -join ',') -eq '0.0.0.0-100.79.255.255,100.80.0.1-255.255.255.255') 'address borrow'
Assert-RemoteTest (((Get-OtherAddresses '100.80.255.255') -join ',') -eq '0.0.0.0-100.80.255.254,100.81.0.0-255.255.255.255') 'address carry'
Assert-RemoteTest (($tcp -join ',') -eq '47984,48010') 'only encrypted control and RTSP'
Assert-RemoteTest (($udp -join ',') -eq '47998,47999,48000') 'only video, control and audio'
Write-Output "Remote policy tests passed ($checks assertions)."
