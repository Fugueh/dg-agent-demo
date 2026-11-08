# Windows bootstrap: works even when Python is not on PATH.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$settingsFile = Join-Path $PSScriptRoot '.python-path'
$forward = @($args | Where-Object { $_ -ne '--choose-python' })
$choose = $args -contains '--choose-python'
function Test-Interpreter([string]$candidate) {
    if (-not $candidate -or -not (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $false }
    try {
        & $candidate -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}
$candidates = [System.Collections.Generic.List[string]]::new()
if (Test-Path -LiteralPath $settingsFile) { $candidates.Add((Get-Content -LiteralPath $settingsFile -Raw).Trim()) }
$candidates.Add((Join-Path $PSScriptRoot '.venv\Scripts\python.exe'))
foreach ($prefix in @($env:CONDA_PREFIX, $env:VIRTUAL_ENV)) {
    if ($prefix) { $candidates.Add((Join-Path $prefix 'python.exe')); $candidates.Add((Join-Path $prefix 'Scripts\python.exe')) }
}
$pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
if ($pythonCommand) { $candidates.Add($pythonCommand.Source) }
$pyCommand = Get-Command py.exe -ErrorAction SilentlyContinue
if ($pyCommand) {
    try { $found = & $pyCommand.Source -3 -c 'import sys; print(sys.executable)' 2>$null; if ($LASTEXITCODE -eq 0) { $candidates.Add(($found | Select-Object -Last 1)) } } catch {}
}
foreach ($base in @($env:USERPROFILE, $env:ProgramData)) {
    foreach ($folder in @('miniforge3','miniconda3','anaconda3')) {
        $homePath = Join-Path $base $folder
        $candidates.Add((Join-Path $homePath 'python.exe'))
        Get-ChildItem -LiteralPath (Join-Path $homePath 'envs') -Directory -ErrorAction SilentlyContinue | ForEach-Object { $candidates.Add((Join-Path $_.FullName 'python.exe')) }
    }
}
Get-ChildItem -Path "$env:LocalAppData\Programs\Python\Python*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object { $candidates.Add($_.FullName) }
$valid = @($candidates | Select-Object -Unique | Where-Object { Test-Interpreter $_ })
$pythonPath = if ($valid.Count) { $valid[0] } else { $null }
if ($choose -or -not $pythonPath) {
    Write-Host '选择 Python 3.9+ 解释器（可使用已有 conda 或 venv 环境）：'
    for ($i=0; $i -lt $valid.Count; $i++) { Write-Host "$($i+1). $($valid[$i])" }
    while ($true) {
        $answer = Read-Host '输入编号或 python.exe 完整路径；D 打开下载页；Q 退出'
        if ($answer -eq 'q') { exit 0 }
        if ($answer -eq 'd') { Start-Process 'https://www.python.org/downloads/'; continue }
        $number = 0
        if ([int]::TryParse($answer, [ref]$number) -and $number -ge 1 -and $number -le $valid.Count) { $candidate = $valid[$number-1] } else { $candidate = $answer.Trim().Trim('"') }
        if (Test-Interpreter $candidate) {
            $pythonPath = (Resolve-Path -LiteralPath $candidate).Path
            [IO.File]::WriteAllText($settingsFile, $pythonPath)
            break
        }
        Write-Host '路径无效、无法运行或版本低于 Python 3.9，请重新输入。'
    }
}
Write-Host "使用解释器：$pythonPath"
# 已有解释器直接运行，不修改用户的 conda/venv，也不强制联网安装可选依赖。
# 包不安装进解释器，直接从 src/ 加载（launch 再把同样的 PYTHONPATH 传给 serve 子进程）。
$env:PYTHONPATH = (@((Join-Path $PSScriptRoot 'src'), $env:PYTHONPATH) | Where-Object { $_ }) -join ';'
& $pythonPath -m ligand_demo launch --no-venv @forward
exit $LASTEXITCODE
