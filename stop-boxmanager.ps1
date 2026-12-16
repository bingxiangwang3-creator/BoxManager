[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot
$port = 8008
$pidFile = Join-Path $repo 'logs\boxmanager.pid'

if (Test-Path -LiteralPath $pidFile) {
    $procId = [int](Get-Content -LiteralPath $pidFile -Raw)
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($proc) {
        Stop-Process -Id $procId -Force
        Write-Host "元件盒子已停止（PID $procId）。"
    }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
} else {
    $conn = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($conn) {
        Stop-Process -Id $conn.OwningProcess -Force
        Write-Host "已停止占用端口 $port 的进程（PID $($conn.OwningProcess)）。"
    } else {
        Write-Host "元件盒子没有在运行。"
    }
}