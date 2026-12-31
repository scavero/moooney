# Pasos 2, 3 y 4 del README en Windows PowerShell 5.1, sin git, Python ni uv. La máquina es de usar y tirar.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$ordenes = "$env:RUNNER_TEMP\ordenes"
$logs = "$env:RUNNER_TEMP\logs"
New-Item -ItemType Directory -Force $logs | Out-Null
$resumen = $env:GITHUB_STEP_SUMMARY

function Titulo($t) { Write-Host "`n===== $t =====" }
function RutaRegistro($ambito) { [Environment]::GetEnvironmentVariable('Path', $ambito) }
function PathDeTerminalNueva { (RutaRegistro 'Machine').TrimEnd(';') + ';' + (RutaRegistro 'User') }
function Donde($nombre) {
  $c = @(Get-Command $nombre -All -ErrorAction SilentlyContinue | ForEach-Object { $_.Source })
  if ($c) { "$nombre : " + ($c -join ' | ') } else { "$nombre : no está" }
}

Set-Location $env:USERPROFILE  # una terminal nueva se abre aqui, no dentro del repositorio

Titulo 'INVENTARIO (la máquina tal como llega)'
$so = Get-CimInstance Win32_OperatingSystem
"$($so.Caption) $($so.Version) $($so.OSArchitecture); $((Get-CimInstance Win32_Processor | Select-Object -First 1).Name)"
"PowerShell $($PSVersionTable.PSVersion); política de ejecución (LocalMachine): $(Get-ExecutionPolicy -Scope LocalMachine)"
'git', 'python', 'python3', 'py', 'uv', 'curl.exe', 'brew', 'winget' | ForEach-Object { Donde $_ }
$clavesPython = 'HKLM:\SOFTWARE\Python', 'HKLM:\SOFTWARE\WOW6432Node\Python', 'HKCU:\Software\Python'
foreach ($k in $clavesPython) {
  Get-ChildItem "$k\*\*\InstallPath" -ErrorAction SilentlyContinue | ForEach-Object { "Python en el registro: $($_.Name) -> $($_.GetValue(''))" }
}
"Python en la caché de herramientas: $((Get-ChildItem "$env:RUNNER_TOOL_CACHE\Python" -ErrorAction SilentlyContinue).Name -join ', ')"

Titulo 'QUITAR git, Python y uv'
foreach ($ambito in 'Machine', 'User') {
  $quedan = @()
  foreach ($dir in ((RutaRegistro $ambito) -split ';' | Where-Object { $_ })) {
    $real = [Environment]::ExpandEnvironmentVariables($dir)
    if (@('git.exe', 'git.cmd', 'python.exe', 'python3.exe', 'uv.exe', 'uvx.exe' | Where-Object { Test-Path (Join-Path $real $_) })) {
      "fuera del PATH ($ambito): $dir"
    } else { $quedan += $dir }
  }
  [Environment]::SetEnvironmentVariable('Path', ($quedan -join ';'), $ambito)
}
foreach ($k in $clavesPython) {
  if (Test-Path $k) { Rename-Item $k 'Python.oculto'; "registro escondido: $k" }
}
# El Windows 11 de casa no deja ejecutar guiones; Windows Server sí.
try { Set-ExecutionPolicy Restricted -Scope LocalMachine -Force } catch { "aviso al fijar la politica: $($_.Exception.Message)" }
"política de ejecución (LocalMachine) para la prueba: $(Get-ExecutionPolicy -Scope LocalMachine)"

# Fuera las variables de GitHub Actions (el instalador de uv escribe en GITHUB_PATH) y las que desvían a uv.
Get-ChildItem env: | Where-Object { $_.Name -match '^(GITHUB_|RUNNER_|ACTIONS_|UV_|XDG_|PYTHON|pythonLocation|PSExecutionPolicyPreference|CI$)' } |
  ForEach-Object { Remove-Item "env:$($_.Name)" -ErrorAction SilentlyContinue }
$env:PSModulePath = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')

# Una terminal: un powershell.exe nuevo al que le llega por la entrada lo que escribiría la persona.
function Terminal($nombre, $lineas) {
  Set-Content "$logs\$nombre.entrada" $lineas -Encoding ASCII
  Start-Process powershell.exe -ArgumentList '-NoLogo', '-Command', '-' -PassThru -NoNewWindow `
    -RedirectStandardInput "$logs\$nombre.entrada" -RedirectStandardOutput "$logs\$nombre.salida" -RedirectStandardError "$logs\$nombre.error"
}
function Enseña($nombre) {
  Get-Content "$logs\$nombre.salida", "$logs\$nombre.error" -ErrorAction SilentlyContinue
}

Titulo 'PASO 2, en Windows PowerShell'
$env:Path = PathDeTerminalNueva
$paso2 = (Get-Content "$ordenes\paso2-win" -Raw).Trim()
$comprobar = 'if (Get-Command uvx -ErrorAction SilentlyContinue) { "SIN CERRAR: uvx se encuentra" } else { "SIN CERRAR: uvx no se encuentra" }'
$gitAqui = 'if (Get-Command git -ErrorAction SilentlyContinue) { "GIT PRESENTE" } else { "git no se encuentra" }'
$reloj = [Diagnostics.Stopwatch]::StartNew()
$p = Terminal 'paso2' @('$PSVersionTable.PSVersion.ToString()', $gitAqui, $paso2, $comprobar)
if (-not $p.WaitForExit(300000)) { taskkill /T /F /PID $p.Id; Enseña 'paso2'; throw 'el paso 2 no acaba en 5 minutos' }
$tInstalar = $reloj.Elapsed.TotalSeconds
Enseña 'paso2'
if (Select-String -Path "$logs\paso2.salida" -Pattern 'GIT PRESENTE') { throw 'git sigue en la terminal' }

Titulo 'PASO 3, terminal nueva: el PATH sale del registro'
"PATH del equipo (HKLM): $(RutaRegistro 'Machine')"
"PATH del usuario (HKCU): $(RutaRegistro 'User')"
$env:Path = PathDeTerminalNueva
'git', 'python', 'python3', 'py', 'uv', 'uvx' | ForEach-Object { Donde $_ }
if (Get-Command git -ErrorAction SilentlyContinue) { throw 'git sigue en la terminal nueva' }
if (-not (Get-Command uvx -ErrorAction SilentlyContinue)) { throw 'uvx no se encuentra en una terminal nueva' }

function Arrancar($nombre) {
  $reloj = [Diagnostics.Stopwatch]::StartNew()
  $p = Terminal $nombre @((Get-Content "$ordenes\paso4" -Raw).Trim())
  try {
    while ($true) {
      try {
        $en = (Invoke-WebRequest http://127.0.0.1:8765 -UseBasicParsing -Headers @{ 'Accept-Language' = 'en' } -TimeoutSec 10).Content
        break
      } catch {
        if ($p.HasExited) { throw "${nombre}: la orden ha terminado sin servir nada" }
        if ($reloj.Elapsed.TotalSeconds -gt 600) { throw "${nombre}: sin respuesta en 10 minutos" }
        Start-Sleep -Milliseconds 500
      }
    }
    $segundos = $reloj.Elapsed.TotalSeconds
    $r = Invoke-WebRequest http://127.0.0.1:8765 -UseBasicParsing -Headers @{ 'Accept-Language' = 'es' } -TimeoutSec 30
    $es = [Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray())
    if (-not $en.Contains('Start with a bank statement')) { throw "${nombre}: la página en inglés no es la esperada" }
    if (-not $es.Contains('Empieza con un extracto')) { throw "${nombre}: la página en castellano no es la esperada" }
    Write-Host "la página responde en $([math]::Round($segundos, 1)) s, en inglés y en castellano"
    $pidWeb = (Get-NetTCPConnection -LocalPort 8765 -State Listen | Select-Object -First 1).OwningProcess
    $exe = (Get-Process -Id $pidWeb).Path
    Write-Host "atiende: $exe"
    $cfg = Join-Path (Split-Path (Split-Path $exe)) 'pyvenv.cfg'
    if (Test-Path $cfg) { Get-Content $cfg | Where-Object { $_ -match '^(home|version)' } | ForEach-Object { Write-Host "  $_" } }
  } finally {
    if (-not $p.HasExited) { taskkill /T /F /PID $p.Id | Out-Host }
    Enseña $nombre | Out-Host
  }
  Start-Sleep 3
  if (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue) { throw 'el puerto sigue ocupado' }
  $segundos
}

Titulo 'PASO 4'
$t1 = Arrancar 'paso4'
Titulo 'PASO 4 otra vez (volver otro día)'
$t2 = Arrancar 'paso4-otra-vez'

Titulo 'Python y tamaños'
& uv python find
& uv python list --only-installed
function MB($r) { [math]::Round((Get-ChildItem $r -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1MB) }
$mbUv = MB "$env:USERPROFILE\.local\bin"
$mbPython = MB "$env:APPDATA\uv\python"
$mbCache = MB "$env:LOCALAPPDATA\uv\cache"

$tabla = "| Sistema | Instalar uv (s) | Primer arranque (s) | Total (s) | Segundo arranque (s) | MB uv / Python bajado / caché |`n|---|---|---|---|---|---|`n" +
  ('| Windows | {0:N1} | {1:N1} | {2:N1} | {3:N1} | {4} / {5} / {6} |' -f $tInstalar, $t1, ($tInstalar + $t1), $t2, $mbUv, $mbPython, $mbCache)
$tabla
Add-Content $resumen $tabla -Encoding UTF8
