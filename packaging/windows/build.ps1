# Gera os pacotes do LiveView para Windows 11 x64:
#   dist\LiveView-Setup-<versão>-x64.exe          (instalador Inno Setup)
#   dist\LiveView-<versão>-windows-x64-portable.zip (pasta portátil)
#
# Requer: Python 3.12 x64, 7z, acesso à internet (libmpv + Deno + pip).
# Uso: powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$InitPy = Get-Content (Join-Path $Root "liveview\__init__.py") -Raw
if ($InitPy -match '__version__\s*=\s*"([^"]+)"') { $Version = $Matches[1] } else { throw "versão não encontrada" }

$Work = Join-Path $Root "build\windows"
$Cache = Join-Path $Work "cache"
$Dist = Join-Path $Root "dist"
New-Item -ItemType Directory -Force -Path $Work, $Cache, $Dist | Out-Null

$MpvUrl = if ($env:LIVEVIEW_MPV_DEV_URL) { $env:LIVEVIEW_MPV_DEV_URL } else { "https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261210/mpv-dev-x86_64-20261210-git-afd386480c.7z" }
$DenoUrl = if ($env:LIVEVIEW_DENO_URL) { $env:LIVEVIEW_DENO_URL } else { "https://github.com/denoland/deno/releases/download/v2.9.9/deno-x86_64-pc-windows-msvc.zip" }

function Get-Cached([string]$Url, [string]$Dest) {
    if (-not (Test-Path $Dest) -or (Get-Item $Dest).Length -eq 0) {
        Write-Host "  baixando $(Split-Path $Dest -Leaf)"
        & curl.exe -fsSL --retry 3 -o $Dest $Url
        if ($LASTEXITCODE -ne 0) { throw "falha ao baixar $Url" }
    }
}

Write-Host "== dependências Python"
$env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
& python -m pip install --upgrade --no-cache-dir `
    "PySide6-Essentials==6.9.3" "PySide6-Addons==6.9.3" "requests==2.34.2" "websockets==17.4" `
    "Pillow==13.0.0" "cryptography==51.0.1" "yt-dlp==2026.12.12" "yt-dlp-ejs==0.9.0" `
    "pyinstaller==6.22.3"
if ($LASTEXITCODE -ne 0) { throw "pip install falhou" }

Write-Host "== libmpv e Deno"
$Mpv7z = Join-Path $Cache "mpv-dev.7z"
Get-Cached $MpvUrl $Mpv7z
$MpvDir = Join-Path $Work "mpv-dev"
if (-not (Test-Path (Join-Path $MpvDir "libmpv-2.dll"))) {
    Remove-Item -Recurse -Force $MpvDir -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $MpvDir | Out-Null
    & 7z x $Mpv7z "-o$MpvDir" -y | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "falha ao extrair mpv-dev" }
}
$Libmpv = (Get-ChildItem -Path $MpvDir -Recurse -Filter "libmpv-2.dll" | Select-Object -First 1).FullName
if (-not $Libmpv) { throw "libmpv-2.dll não encontrada no pacote mpv-dev" }

$DenoZip = Join-Path $Cache "deno.zip"
Get-Cached $DenoUrl $DenoZip
$DenoDir = Join-Path $Work "deno"
if (-not (Test-Path (Join-Path $DenoDir "deno.exe"))) {
    Remove-Item -Recurse -Force $DenoDir -ErrorAction SilentlyContinue
    Expand-Archive -Path $DenoZip -DestinationPath $DenoDir -Force
}
$Deno = Join-Path $DenoDir "deno.exe"
if (-not (Test-Path $Deno)) { throw "deno.exe não encontrado" }
& $Deno --version | Select-Object -First 1

Write-Host "== arquivo de versão do executável"
$Parts = @($Version.Split(".") | ForEach-Object { [int]($_ -replace '\D', '') })
while ($Parts.Count -lt 4) { $Parts += 0 }
$VerTuple = "($($Parts[0]),$($Parts[1]),$($Parts[2]),$($Parts[3]))"
$VerFile = Join-Path $Work "version_info.txt"
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=$VerTuple, prodvers=$VerTuple, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0,0)),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName','LiveView contributors'),
        StringStruct('FileDescription','LiveView — lives, vídeos e chats da Kick, Twitch e YouTube'),
        StringStruct('FileVersion','$Version'),
        StringStruct('InternalName','LiveView'),
        StringStruct('LegalCopyright','MIT License'),
        StringStruct('OriginalFilename','LiveView.exe'),
        StringStruct('ProductName','LiveView'),
        StringStruct('ProductVersion','$Version')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content -Encoding UTF8 $VerFile

Write-Host "== PyInstaller"
$env:LIVEVIEW_BUNDLE_LIBMPV = $Libmpv
$env:LIVEVIEW_BUNDLE_DENO = $Deno
$env:LIVEVIEW_ICON = (Join-Path $Root "packaging\icons\liveview.ico")
$env:LIVEVIEW_VERSION_FILE = $VerFile
Remove-Item -Recurse -Force (Join-Path $Work "dist"), (Join-Path $Work "work") -ErrorAction SilentlyContinue
& python -m PyInstaller --noconfirm --clean `
    --distpath (Join-Path $Work "dist") --workpath (Join-Path $Work "work") `
    (Join-Path $Root "packaging\pyinstaller\liveview.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falhou" }
$AppDir = Join-Path $Work "dist\LiveView"
$Exe = Join-Path $AppDir "LiveView.exe"
if (-not (Test-Path $Exe)) { throw "LiveView.exe não foi gerado" }

Write-Host "== arquivos da interface nova (WebEngine + página)"
foreach ($nome in @("QtWebEngineProcess.exe", "Qt6WebEngineCore.dll", "qtwebengine_resources.pak", "icudtl.dat", "pt-BR.pak", "en-US.pak")) {
    if (-not (Get-ChildItem -Path $AppDir -Recurse -File -Filter $nome | Select-Object -First 1)) { throw "$nome não está no pacote" }
}
if (-not (Get-ChildItem -Path $AppDir -Recurse -File -Filter "index.html" | Where-Object { $_.FullName -like "*\liveview\nova\pagina\index.html" })) {
    throw "a página da interface nova não está no pacote"
}

Write-Host "== autoteste do pacote (libmpv + render + vídeo local)"
$SelfOut = Join-Path $Work "selftest.json"
Remove-Item -Force $SelfOut -ErrorAction SilentlyContinue
$Sample = Join-Path $Root "tests\assets\sample.mp4"
$Proc = Start-Process -FilePath $Exe -ArgumentList @("--self-test", "`"$Sample`"", "--self-test-out", "`"$SelfOut`"") -WorkingDirectory $Root -PassThru -Wait
if (Test-Path $SelfOut) { Get-Content $SelfOut -Raw | Write-Host }
if ($Proc.ExitCode -ne 0) { throw "autoteste falhou (código $($Proc.ExitCode))" }
$SelfJson = Get-Content $SelfOut -Raw | ConvertFrom-Json
if (-not $SelfJson.ok) { throw "autoteste não retornou ok=true" }

Write-Host "== autoteste da interface nova (página + vídeo local)"
Remove-Item -Force $SelfOut -ErrorAction SilentlyContinue
$Proc = Start-Process -FilePath $Exe -ArgumentList @("--nova-interface", "--self-test", "`"$Sample`"", "--self-test-out", "`"$SelfOut`"") -WorkingDirectory $Root -PassThru -Wait
if (Test-Path $SelfOut) { Get-Content $SelfOut -Raw | Write-Host }
if ($Proc.ExitCode -ne 0) { throw "autoteste da interface nova falhou (código $($Proc.ExitCode))" }

Write-Host "== pacote portátil (.zip)"
$Zip = Join-Path $Dist "LiveView-$Version-windows-x64-portable.zip"
Remove-Item -Force $Zip -ErrorAction SilentlyContinue
Compress-Archive -Path $AppDir -DestinationPath $Zip -CompressionLevel Optimal

Write-Host "== instalador (Inno Setup)"
$Iscc = $null
$Cmd = Get-Command iscc -ErrorAction SilentlyContinue
if ($Cmd) { $Iscc = $Cmd.Source }
foreach ($p in @("C:\Program Files (x86)\Inno Setup 6\ISCC.exe", "C:\Program Files\Inno Setup 6\ISCC.exe")) {
    if (-not $Iscc -and (Test-Path $p)) { $Iscc = $p }
}
if (-not $Iscc) {
    Write-Host "  instalando Inno Setup via Chocolatey..."
    & choco install innosetup -y --no-progress
    foreach ($p in @("C:\Program Files (x86)\Inno Setup 6\ISCC.exe", "C:\Program Files\Inno Setup 6\ISCC.exe")) {
        if (-not $Iscc -and (Test-Path $p)) { $Iscc = $p }
    }
}
if (-not $Iscc) { throw "ISCC.exe (Inno Setup) não encontrado" }
& $Iscc "/DStageDir=$AppDir" "/DAppVersion=$Version" "/DOutputDir=$Dist" (Join-Path $Root "packaging\windows\installer.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup falhou" }

$Setup = Join-Path $Dist "LiveView-Setup-$Version-x64.exe"
if (-not (Test-Path $Setup)) { throw "instalador não foi gerado" }
Write-Host "== pronto"
Get-Item $Setup, $Zip | ForEach-Object { Write-Host ("  {0}  ({1:N1} MB)" -f $_.FullName, ($_.Length / 1MB)) }
