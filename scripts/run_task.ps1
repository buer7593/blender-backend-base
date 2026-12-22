param(
    [Parameter()]
    [string]$Task,

    [string]$Params = "",
    [string]$ParamsJson = "",
    [string]$Blender = "",
    [string]$JobId = "",
    [switch]$ListTasks
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Runner = Join-Path $ProjectRoot "backend\run_blender_task.py"
$Python = "python"
if (!$ListTasks -and [string]::IsNullOrWhiteSpace($Task)) { throw "Specify -Task or -ListTasks." }
if ($Params) { $Params = (Resolve-Path -LiteralPath $Params).Path }

if ([string]::IsNullOrWhiteSpace($Blender)) {
    $Blender = $env:BLENDER_EXE
    if (!$Blender) {
        $candidate = Get-Command blender -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($candidate) { $Blender = $candidate.Source }
        elseif ($env:ProgramFiles) {
            $standard = Join-Path $env:ProgramFiles "Blender Foundation\Blender 5.3\blender.exe"
            if (Test-Path -LiteralPath $standard -PathType Leaf) { $Blender = $standard }
        }
    }
}
if ($Blender -and !(Test-Path -LiteralPath $Blender -PathType Leaf)) { throw "Blender executable not found." }

$runnerArgs = @("--project-root", $ProjectRoot)
if ($ListTasks) {
    $runnerArgs += "--list-tasks"
} else {
    $runnerArgs += @("--task", $Task)
}
if (-not [string]::IsNullOrWhiteSpace($JobId)) {
    $runnerArgs += @("--job-id", $JobId)
}
if (-not [string]::IsNullOrWhiteSpace($Params)) {
    $runnerArgs += @("--params", (Resolve-Path -LiteralPath $Params).Path)
}
if (-not [string]::IsNullOrWhiteSpace($ParamsJson)) {
    $runnerArgs += @("--params-json", $ParamsJson)
}

Push-Location -LiteralPath $ProjectRoot
try {
    if ($Blender) {
        & $Blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python $Runner -- @runnerArgs
    } elseif ($ListTasks) {
        & $Python $Runner @runnerArgs
    } else {
        throw "Set -Blender or BLENDER_EXE to run a Blender task."
    }
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code
