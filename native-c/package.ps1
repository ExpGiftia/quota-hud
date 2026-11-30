$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$release = Join-Path $project 'dist'
$name = 'QuotaHUD-C'
$folder = Join-Path $release $name

& (Join-Path $PSScriptRoot 'build.cmd')
if ($LASTEXITCODE -ne 0) { throw "C build failed ($LASTEXITCODE)." }
& (Join-Path $PSScriptRoot 'out/quota-test.exe')
if ($LASTEXITCODE -ne 0) { throw "C parser tests failed ($LASTEXITCODE)." }

$staging = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString())
$payload = Join-Path $staging $name
try {
    New-Item -ItemType Directory -Path $payload, $folder -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'out/QuotaHUD.exe') -Destination (Join-Path $payload "$name.exe")
    Copy-Item -LiteralPath (Join-Path $project 'LICENSE') -Destination $payload
    $instructions = @'
Windows 10/11 x64. Extract the folder to a writable location, then run QuotaHUD-C.exe.
The executable uses Windows system libraries. No Python, Qt, or Visual C++ Redistributable installation is required.
Settings and cached readings are stored in the data folder created next to the executable.
'@
    Set-Content -LiteralPath (Join-Path $payload 'Readme.txt') -Value $instructions -Encoding UTF8
    $archive = Join-Path $staging "$name.zip"
    Compress-Archive -LiteralPath $payload -DestinationPath $archive
    foreach ($file in 'QuotaHUD-C.exe', 'LICENSE', 'Readme.txt') {
        Copy-Item -LiteralPath (Join-Path $payload $file) -Destination $folder -Force
    }
    Copy-Item -LiteralPath $archive -Destination $release -Force
    Write-Output (Join-Path $release "$name.zip")
} finally {
    if (Test-Path -LiteralPath $staging -PathType Container) {
        $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
        $resolved = (Get-Item -LiteralPath $staging).FullName
        if ($resolved.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $resolved -Recurse -Force
        }
    }
}
