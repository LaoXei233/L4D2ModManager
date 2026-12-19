$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:PYTHONIOENCODING = "utf-8"

function Invoke-Native {
    param([scriptblock]$Block, [string]$What)
    $ErrorActionPreference = "Continue"
    & $Block 2>&1 | ForEach-Object { Write-Host $_ }
    $code = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($code -ne 0) { throw "$What failed with exit code $code" }
}

Write-Host "[1/2] PyInstaller build..."
Invoke-Native -What "PyInstaller" -Block {
    py -3 -m PyInstaller --noconfirm --clean --windowed --onefile `
        --name L4D2ModManager --icon assets\icon.ico `
        --add-data "assets\icon.ico;assets" `
        --add-data "l4d2mm\web;l4d2mm\web" `
        --collect-all webview `
        l4d2_manager.py
}

Write-Host "[2/2] Inno Setup installer..."
$candidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 7\ISCC.exe"
)
$iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    throw "ISCC.exe not found. Install Inno Setup 6/7 (winget install JRSoftware.InnoSetup)."
}
Invoke-Native -What "ISCC" -Block { & $iscc installer.iss }

Write-Host "Done:"
Get-ChildItem dist\L4D2ModManager*.exe | Select-Object Name, Length | Format-Table -AutoSize
