[CmdletBinding()]
param([switch]$NoBrowser)

$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot
$port = 8008
$venvServe = Join-Path $repo '.venv\Scripts\waitress-serve.exe'
$logs = Join-Path $repo 'logs'
if (-not (Test-Path -LiteralPath $logs)) { New-Item -ItemType Directory -Path $logs | Out-Null }
$outLog = Join-Path $logs 'boxmanager.out.log'
$errLog = Join-Path $logs 'boxmanager.err.log'
$pidFile = Join-Path $logs 'boxmanager.pid'
$url = "http://127.0.0.1:$port/box/"

if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
    Write-Host "元件盒子已经在运行：$url"
    if (-not $NoBrowser) { Start-Process $url }
    exit 0
}

$lanIp = $null
try {
    $profile = Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { $_.IPv4Connectivity -eq 'Internet' } | Select-Object -First 1
    if ($profile) {
        $lanIp = (Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias $profile.InterfaceAlias -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -notlike '127.*' } | Select-Object -First 1).IPAddress
    }
} catch {}
if ($lanIp) {
    [System.IO.File]::WriteAllText((Join-Path $repo 'lan_host.txt'), ("{0}:{1}" -f $lanIp, $port), (New-Object System.Text.UTF8Encoding($false)))
}

$proc = Start-Process -FilePath $venvServe -ArgumentList @("--listen=0.0.0.0:$port", 'boxmanager.wsgi:application') -WorkingDirectory $repo -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru -WindowStyle Hidden
Set-Content -LiteralPath $pidFile -Value $proc.Id -NoNewline

$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) { $ready = $true; break }
}
if (-not $ready) {
    throw "元件盒子未能在端口 $port 启动，请查看 $errLog"
}
Write-Host "元件盒子已启动：$url"
if ($lanIp) { Write-Host "手机局域网地址：http://$lanIp`:$port/box/" }
Write-Host "默认账号：admin  密码：admin"
Write-Host "日志：$outLog / $errLog"
if (-not $NoBrowser) { Start-Process $url }