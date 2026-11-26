# 构建 Windows 便携版：内置 Python 运行时，目标机器无需安装 Python。
#
# 用法（在项目根目录）：
#   powershell -ExecutionPolicy Bypass -File tools\build_portable.ps1
# 产物：
#   dist\AIchatExport-portable\            可直接双击 start.bat
#   dist\AIchatExport-portable.zip         发给别人解压即用

param(
    [string]$PythonVersion = "3.13.7",
    [string]$OutDir = "dist\AIchatExport-portable",
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$out = Join-Path $root $OutDir
$runtime = Join-Path $out "runtime"
$sitePackages = Join-Path $runtime "Lib\site-packages"

function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }

Step "清理输出目录: $out"
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Path $runtime -Force | Out-Null
New-Item -ItemType Directory -Path $sitePackages -Force | Out-Null

$zipPath = Join-Path $env:TEMP "python-$PythonVersion-embed-amd64.zip"
if (-not (Test-Path $zipPath)) {
    Step "下载 Python $PythonVersion embeddable"
    Invoke-WebRequest -UseBasicParsing `
        -Uri "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" `
        -OutFile $zipPath
}

Step "解压运行时"
Expand-Archive -Path $zipPath -DestinationPath $runtime -Force

Step "启用 site-packages"
$pth = Get-ChildItem $runtime -Filter "python*._pth" | Select-Object -First 1
if (-not $pth) { throw "找不到 python*._pth" }
$lines = Get-Content $pth.FullName
$lines = $lines | ForEach-Object { $_ -replace '^#\s*import site', 'import site' }
if ($lines -notcontains "Lib\site-packages") { $lines += "Lib\site-packages" }
Set-Content -Path $pth.FullName -Value $lines -Encoding ASCII

Step "安装 pip（到便携运行时）"
$getPip = Join-Path $env:TEMP "get-pip.py"
if (-not (Test-Path $getPip)) {
    Invoke-WebRequest -UseBasicParsing -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getPip
}
& "$runtime\python.exe" $getPip --no-warn-script-location
if ($LASTEXITCODE -ne 0) { throw "get-pip 失败" }

Step "安装依赖"
& "$runtime\python.exe" -m pip install --no-warn-script-location --disable-pip-version-check `
    pydantic PyYAML requests
if ($LASTEXITCODE -ne 0) { throw "依赖安装失败" }

Step "复制程序文件"
Copy-Item -Path (Join-Path $root "aichatexport") -Destination $out -Recurse
Copy-Item -Path (Join-Path $root "config") -Destination $out -Recurse
foreach ($file in @("launcher.py", "start.bat", "README.md", "pyproject.toml")) {
    Copy-Item -Path (Join-Path $root $file) -Destination $out
}
if (Test-Path (Join-Path $root "docs")) {
    Copy-Item -Path (Join-Path $root "docs") -Destination $out -Recurse
}

Step "复制使用说明与快捷方式工具"
# 单一来源：docs\AichatExport使用说明.md，避免脚本里的说明与仓库文档不一致
Copy-Item -Path (Join-Path $root "docs\AichatExport使用说明.md") -Destination (Join-Path $out "使用说明.txt") -Force

$shortcut = @'
@echo off
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; ^
   $sc = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'AIchatExport.lnk')); ^
   $sc.TargetPath = (Join-Path '%~dp0' 'start.bat'); ^
   $sc.WorkingDirectory = '%~dp0'; ^
   $sc.IconLocation = '%SystemRoot%\System32\shell32.dll,13'; ^
   $sc.Save()"
echo Shortcut created on Desktop: AIchatExport
pause
'@
Set-Content -Path (Join-Path $out "创建桌面快捷方式.bat") -Value $shortcut -Encoding ASCII

Step "冒烟测试（导入依赖与程序包）"
& "$runtime\python.exe" -c "import sys; sys.path.insert(0, '.'); import pydantic, yaml, requests, aichatexport.server; print('portable runtime OK')"
if ($LASTEXITCODE -ne 0) { throw "冒烟测试失败" }

if (-not $SkipZip) {
    Step "打包 zip"
    $zipOut = Join-Path $root "dist\AIchatExport-portable.zip"
    if (Test-Path $zipOut) { Remove-Item -Force $zipOut }
    Compress-Archive -Path (Join-Path $out "*") -DestinationPath $zipOut -CompressionLevel Optimal
}

$size = (Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ""
Write-Host ("完成：{0}（{1:N1} MB）" -f $out, $size) -ForegroundColor Green
if (-not $SkipZip) {
    Write-Host ("压缩包：{0}" -f (Join-Path $root "dist\AIchatExport-portable.zip")) -ForegroundColor Green
}


