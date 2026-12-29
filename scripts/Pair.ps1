param([Parameter(Mandatory)][ValidatePattern('^[0-9]{4}$')][string]$Pin,
      [Parameter(Mandatory)][switch]$Loopback, [string]$Name='LocalQtTest')
if (!$Loopback) { throw 'Test pairing only accepts localhost.' }
$Pin | python (Join-Path $PSScriptRoot 'host.py') pair-local $Name
exit $LASTEXITCODE
