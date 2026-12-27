# Builds build\installer\Index-Setup.exe. Needs Node, uv and Inno Setup 6.
$ErrorActionPreference = 'Continue'  # native tools log to stderr; failures are caught by exit code
$root = Split-Path $PSScriptRoot
Push-Location $root
try {
    Push-Location apps\frontend; npm ci; if ($LASTEXITCODE) { throw 'npm ci failed' }; npm run build; if ($LASTEXITCODE) { throw 'interface build failed' }; Pop-Location
    uv run --locked pyinstaller "$root\packaging\index.py" --name Index --windowed --noconfirm --icon "$root\packaging\index.ico" `
        --paths "$root" --distpath build\app --workpath build\work --specpath build `
        --add-data "$root\apps\frontend\dist;apps\frontend\dist" `
        --add-data "$root\backend\database\migrations;backend\database\migrations" `
        --collect-submodules uvicorn --collect-submodules mcp.client --collect-submodules mcp.shared --collect-submodules mcp.os --copy-metadata keyring --collect-data tzdata
    if ($LASTEXITCODE) { throw 'PyInstaller failed' }
    $iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) { throw 'Inno Setup 6 is not installed (winget install JRSoftware.InnoSetup)' }
    & $iscc /Q packaging\index.iss
    if ($LASTEXITCODE) { throw 'Inno Setup failed' }
    Write-Host "Built $root\build\installer\Index-Setup.exe"
} finally { Pop-Location }
