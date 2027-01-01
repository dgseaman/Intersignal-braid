param(
    [Parameter(Mandatory=$true)][string]$BuildRoot,
    [string]$InnoSetupCompiler = ""
)
$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") { throw "Run this native build on Windows x64." }
$BraidSourceRoot = Split-Path -Parent $PSScriptRoot
$BraidBuildRoot = [System.IO.Path]::GetFullPath($BuildRoot)
if (Test-Path -LiteralPath $BraidBuildRoot) { throw "Choose a new build folder; existing files will not be replaced." }
New-Item -ItemType Directory -Path $BraidBuildRoot | Out-Null
function Invoke-BraidBuild([string]$Program, [string[]]$CommandArgs) {
    & $Program @CommandArgs
    if ($LASTEXITCODE -ne 0) { throw "Native build step failed: $Program" }
}
Push-Location $BraidSourceRoot
try {
    $BraidEnvironment = Join-Path $BraidBuildRoot "environment"
    Invoke-BraidBuild "py" @("-3.12", "-m", "venv", $BraidEnvironment)
    $BraidPython = Join-Path $BraidEnvironment "Scripts\python.exe"
    Invoke-BraidBuild $BraidPython @("-m", "pip", "install", "-r", "packaging\desktop-requirements.txt")
    Invoke-BraidBuild $BraidPython @("-m", "pip", "install", "pytest", "playwright")
    Invoke-BraidBuild $BraidPython @("-m", "playwright", "install", "chromium")
    Invoke-BraidBuild $BraidPython @("packaging/qualify26.py")
    $BraidDesktopOutput = Join-Path $BraidBuildRoot "desktop"
    Invoke-BraidBuild $BraidPython @("packaging\build_desktop.py", "--output", $BraidDesktopOutput, "--work", (Join-Path $BraidBuildRoot "freeze"))
    $BraidApplicationName = (& $BraidPython -c "from braid_client.release_identity import APP_NAME; print(APP_NAME)").Trim()
    if ($LASTEXITCODE -ne 0) { throw "Could not read the current application identity." }
    if (-not $InnoSetupCompiler -and ${env:ProgramFiles(x86)}) {
        $BraidCompilerCandidate = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
        if (Test-Path -LiteralPath $BraidCompilerCandidate) { $InnoSetupCompiler = $BraidCompilerCandidate }
    }
    $BraidPackageArgs = @("packaging\package_target_native.py", "--app-dir", (Join-Path $BraidDesktopOutput $BraidApplicationName), "--output", (Join-Path $BraidBuildRoot "installers"))
    if ($InnoSetupCompiler) { $BraidPackageArgs += @("--iscc", $InnoSetupCompiler) }
    Invoke-BraidBuild $BraidPython $BraidPackageArgs
} finally {
    Pop-Location
}
