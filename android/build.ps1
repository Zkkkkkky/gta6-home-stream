#Requires -Version 7.0
# PowerShell 7 on Windows. First run downloads pinned dependencies to runtime/.
[CmdletBinding()]
param(
    [string] $Tools = (Join-Path $PSScriptRoot '..\..\串流项目\build\android-tools'),
    [string] $RemoteHost = '',
    [switch] $StageOnly,
    [switch] $TestBaseline
)

$ErrorActionPreference = 'Stop'
if ($TestBaseline -and !$StageOnly) { throw '-TestBaseline requires -StageOnly.' }
$root = Split-Path -Parent $PSScriptRoot
$toolsRoot = (Resolve-Path -LiteralPath $Tools).Path
$jdk = Join-Path $toolsRoot 'jdk-17.0.21.1+2/bin'
$sdk = Join-Path $toolsRoot 'android-15'

$signer = Join-Path $sdk 'lib/apksigner.jar'
$java = Join-Path $jdk 'java.exe'

function Invoke-BuildTool([string] $File, [string[]] $Arguments) {
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$File failed with exit code $LASTEXITCODE." }
}

function Publish-ReleaseFile([string] $Source, [string] $Name) {
    $dest = Join-Path $root "mobile/$Name"
    $temp = "$dest.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::Copy((Resolve-Path -LiteralPath $Source).Path, $temp)
        [IO.File]::Move($temp, $dest, $true)
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
}

Push-Location -LiteralPath $root
try {
    [xml]$manifest = Get-Content -Raw -LiteralPath 'android/AndroidManifest.xml' -Encoding utf8
    $namespace = 'http://schemas.android.com/apk/res/android'
    if ($TestBaseline) {
        [void]$manifest.DocumentElement.SetAttribute('versionCode', $namespace, '4')
        [void]$manifest.DocumentElement.SetAttribute('versionName', $namespace, '2.2-test')
    }
    $versionCode = $manifest.DocumentElement.GetAttribute('versionCode', $namespace)
    $versionName = $manifest.DocumentElement.GetAttribute('versionName', $namespace)
    if ($versionCode -notmatch '^[1-9][0-9]*$' -or [string]::IsNullOrWhiteSpace($versionName)) {
        throw 'AndroidManifest.xml must specify versionCode and versionName.'
    }
    # Build with our local JDK and tools, keeping the original application ID and signing identity.
    $stage = 'runtime/android-build/' + [guid]::NewGuid().ToString('N')
    New-Item -ItemType Directory -Force -Path "$stage/gen","$stage/classes","$stage/dex" | Out-Null
    $compile = @('android/compile.py',$stage,$jdk,$sdk)
    if ($RemoteHost) { $compile += $RemoteHost }
    Invoke-BuildTool 'python.exe' $compile
    if ($TestBaseline) {
        # Relink only the staged manifest. Keep all Java, JNI and assets identical.
        $stagePath = (Resolve-Path -LiteralPath $stage).Path
        $manifest.Save((Join-Path $stagePath 'AndroidManifest.xml'))
        Invoke-BuildTool "$sdk/aapt2.exe" @('link','--manifest',"$stage/AndroidManifest.xml",
            '-I','runtime/upstream/android-37.jar','--rename-manifest-package','cn.home.streamgateway',
            '--min-sdk-version','30','--target-sdk-version','35','-o',"$stage/test-res.apk","$stage/resources.zip")
        $resources = [IO.Compression.ZipFile]::OpenRead((Join-Path $stagePath 'test-res.apk'))
        try {
            $entry = $resources.GetEntry('AndroidManifest.xml')
            $binary = Join-Path $stagePath 'manifest.bin'
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $binary)
        } finally { $resources.Dispose() }
        $base = [IO.Compression.ZipFile]::Open((Join-Path $stagePath 'base.apk'), 'Update')
        try {
            $base.GetEntry('AndroidManifest.xml').Delete()
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($base, $binary, 'AndroidManifest.xml')
        } finally { $base.Dispose() }
    }
    Invoke-BuildTool "$sdk/zipalign.exe" @('-P','16','4',"$stage/base.apk","$stage/aligned.apk")

    # The local signing identity stays under runtime/keys. Retain it for in-place updates.
    # Windows DPAPI protects the random passphrase for this Windows user.
    $keys = (New-Item -ItemType Directory -Force -Path 'runtime/keys').FullName
    $store = Join-Path $keys 'streamgateway.p12'
    $secret = Join-Path $keys 'streamgateway.dpapi'
    $scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
    $oldPass = $env:STREAMGATEWAY_SIGN_PASS
    try {
        if (!(Test-Path -LiteralPath $secret)) {
            if (Test-Path -LiteralPath $store) { throw 'Signing password missing. Restore runtime/keys.' }
            $random = [byte[]]::new(32)
            [Security.Cryptography.RandomNumberGenerator]::Fill($random)
            $protected = [Security.Cryptography.ProtectedData]::Protect($random, $null, $scope)
            [IO.File]::WriteAllBytes($secret, $protected)
        }
        $bytes = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($secret), $null, $scope)
        $env:STREAMGATEWAY_SIGN_PASS = [Convert]::ToBase64String($bytes)
        if (!(Test-Path -LiteralPath $store)) {
            Invoke-BuildTool "$jdk/keytool.exe" @('-J-Duser.language=en','-genkeypair','-storetype','PKCS12','-keystore',$store,
                '-alias','streamgateway','-keyalg','RSA','-keysize','3072','-validity','10000',
                '-dname','CN=Home Stream Gateway','-storepass:env','STREAMGATEWAY_SIGN_PASS')
        }
        Invoke-BuildTool $java @('-jar',$signer,'sign','--ks',$store,'--ks-key-alias','streamgateway',
            '--ks-pass','env:STREAMGATEWAY_SIGN_PASS','--v4-signing-enabled','false',
            '--out',"$stage/signed.apk","$stage/aligned.apk")
    } finally { $env:STREAMGATEWAY_SIGN_PASS = $oldPass }

    $sig = Invoke-BuildTool $java @('-jar',$signer,'verify','--verbose','--print-certs',"$stage/signed.apk")
    $sig | Select-String '^(Verifies|Verified using v3 scheme|Signer #1 certificate SHA-256)'
    Invoke-BuildTool "$sdk/zipalign.exe" @('-c','-P','16','4',"$stage/signed.apk")
    $info = Invoke-BuildTool "$sdk/aapt2.exe" @('dump','badging',"$stage/signed.apk")
    $info | Select-String '^(package|minSdkVersion|targetSdkVersion|launchable-activity|native-code):'
    $expected = "package: name='cn.home.streamgateway' versionCode='$versionCode' versionName='$versionName'"
    foreach ($pattern in @(('^' + [regex]::Escape($expected)),
                            "^minSdkVersion:'30'", "^targetSdkVersion:'35'",
                            "^launchable-activity: name='cn\.home\.streamgateway\.MainActivity'")) {
        if (!($info -cmatch $pattern)) { throw "Failed APK metadata check: $pattern" }
    }
    try {
        $env:STREAMGATEWAY_SIGN_PASS = [Convert]::ToBase64String($bytes)
        Invoke-BuildTool $java @('-cp',$signer,'--source','17','android/SignRelease.java',
            "$stage/signed.apk",$store,$versionCode,$versionName,"$stage/update.json")
    } finally {
        $env:STREAMGATEWAY_SIGN_PASS = $oldPass
        [Array]::Clear($bytes, 0, $bytes.Length)
    }
    $destination = "$stage/signed.apk"
    $metadata = "$stage/update.json"
    if (!$StageOnly) {
        New-Item -ItemType Directory -Force -Path 'mobile' | Out-Null
        Publish-ReleaseFile "$stage/signed.apk" 'GTA6-Home.apk'
        Publish-ReleaseFile "$stage/update.json" 'update.json'
        $destination = 'mobile/GTA6-Home.apk'
        $metadata = 'mobile/update.json'
        # Only this PC opts in. The hook rechecks the published bytes against the signed build.
        if (Test-Path -LiteralPath 'runtime/apk-transfer.json') {
            $expectedHash = (Get-FileHash -LiteralPath "$stage/signed.apk" -Algorithm SHA256).Hash
            Invoke-BuildTool 'python.exe' @('-B','-X','utf8','android/transfer.py',$expectedHash)
        }
    }
    Write-Output "Update metadata: $metadata"
    Get-FileHash -LiteralPath $destination -Algorithm SHA256 | Format-List Path,Hash
} finally { Pop-Location }
