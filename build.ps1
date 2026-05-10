param(
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$AppName = "$([char]0x6E05)$([char]0x8BFB) Reader"

if ($Clean) {
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue ".\build", ".\dist", ".\*.spec"
}

py -m pip install -r requirements.txt

py -m PyInstaller `
    --noconfirm `
    --windowed `
    --name "$AppName" `
    --add-data "qingdu_reader\resources;qingdu_reader\resources" `
    --collect-submodules PySide6.QtCore `
    --collect-submodules PySide6.QtGui `
    --collect-submodules PySide6.QtWidgets `
    main.py

Write-Host ""
Write-Host "Portable app folder created: dist\$AppName" -ForegroundColor Green
Write-Host "Run dist\$AppName\$AppName.exe. Data is stored in %LOCALAPPDATA%\QingduReader."
