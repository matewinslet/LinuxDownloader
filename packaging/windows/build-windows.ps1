# Build Ferospark LDM for Windows (x64): a portable .zip and a per-user installer.
# Runs on a Windows machine with Python 3.12 on PATH (GitHub's windows-latest
# runner, or any Windows 10/11 PC). Bundles Python + deps (PyInstaller) plus
# ffmpeg, ffprobe and deno, so nothing else has to be installed.
#
#   powershell -ExecutionPolicy Bypass -File packaging\windows\build-windows.ps1
# Output: dist\Ferospark_LDM-<ver>-Windows-x64.zip
#         dist\Ferospark_LDM-<ver>-Windows-x64-Setup.exe   (when Inno Setup is available)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest is 10x slower with the bar

$Src  = (Resolve-Path "$PSScriptRoot\..\..").Path
$Ver  = if ($env:VER) { $env:VER.TrimStart("v") } else { "3.1.0" }
$Name = "Ferospark LDM"
$Work = Join-Path $Src "build\windows"
if (Test-Path $Work) { Remove-Item -Recurse -Force $Work }
New-Item -ItemType Directory -Force $Work, "$Src\dist" | Out-Null
Set-Location $Work

Write-Host "==> Python venv + deps"
python -m venv venv
$Py = "$Work\venv\Scripts\python.exe"
& $Py -m pip install -q --upgrade pip
# yt-dlp[default] adds yt-dlp-ejs (YouTube JS challenges), brotli, websockets, mutagen.
& $Py -m pip install -q -r "$Src\packaging\requirements.txt" "yt-dlp[default]" pyinstaller pillow
if ($LASTEXITCODE) { throw "pip failed" }

Write-Host "==> App icon (.ico)"
& $Py -c "from PIL import Image; im=Image.open(r'$Src\icons\linux-downloader-512.png'); im.save('ldm.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"

Write-Host "==> PyInstaller"
& $Py -m PyInstaller --noconfirm --clean --windowed `
  --name "$Name" `
  --icon ldm.ico `
  --add-data "$Src\assets;assets" `
  --add-data "$Src\icons;icons" `
  --add-data "$Src\fonts;fonts" `
  --collect-all curl_cffi `
  --collect-all yt_dlp `
  --collect-all yt_dlp_ejs `
  --hidden-import PyQt6.QtSvg `
  --distpath "$Work\dist" --workpath "$Work\pyi" --specpath "$Work" `
  "$Src\download_manager.py"
if ($LASTEXITCODE) { throw "PyInstaller failed" }

$App = "$Work\dist\$Name"
$Bin = "$App\bin"
New-Item -ItemType Directory -Force $Bin | Out-Null

Write-Host "==> ffmpeg + ffprobe (static, BtbN GPL build)"
Invoke-WebRequest "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip" -OutFile ffmpeg.zip
Expand-Archive ffmpeg.zip ffmpeg-x
foreach ($t in "ffmpeg.exe", "ffprobe.exe") {
  Copy-Item (Get-ChildItem ffmpeg-x -Recurse -Filter $t | Select-Object -First 1).FullName "$Bin\$t"
}

Write-Host "==> deno (yt-dlp's JavaScript runtime for YouTube)"
Invoke-WebRequest "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip" -OutFile deno.zip
Expand-Archive deno.zip deno-x
Copy-Item deno-x\deno.exe "$Bin\deno.exe"

Copy-Item "$Src\LICENSE.txt" "$App\LICENSE.txt"
@"
Ferospark LDM for Windows

Run "Ferospark LDM.exe". The first time, Windows SmartScreen may say
"Windows protected your PC" because the app isn't code-signed yet:
click "More info" then "Run anyway".

Install the Ferospark LDM extension in Firefox (or Chrome/Brave/Edge) so the
Download button appears on web pages. LDM must be running for it to work.

Closing the window keeps LDM running in the system tray (bottom right, you may
need the ^ arrow). Right-click the tray icon to quit.
Settings live in %APPDATA%\ldm; downloads go to your Downloads folder.
"@ | Set-Content "$App\READ ME.txt" -Encoding UTF8

Write-Host "==> Portable .zip"
$Zip = "$Src\dist\Ferospark_LDM-$Ver-Windows-x64.zip"
if (Test-Path $Zip) { Remove-Item $Zip }
Compress-Archive -Path $App -DestinationPath $Zip -CompressionLevel Optimal

Write-Host "==> Installer (Inno Setup)"
$Iscc = (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
if (-not $Iscc) {
  foreach ($p in "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") {
    if (Test-Path $p) { $Iscc = $p }
  }
}
if ($Iscc) {
  & $Iscc /Q "/DAppVer=$Ver" "/DAppSrc=$App" "/DOutDir=$Src\dist" "/DIcon=$Work\ldm.ico" "$PSScriptRoot\ldm.iss"
  if ($LASTEXITCODE) { throw "Inno Setup failed" }
} else {
  Write-Host "   (Inno Setup not found - skipping installer, zip only)"
}
Copy-Item -Recurse -Force $App "$Src\dist\"
Get-ChildItem "$Src\dist\Ferospark_LDM-$Ver-Windows*" | ForEach-Object { "==> Done: $($_.Name) ($([math]::Round($_.Length/1MB)) MB)" }
