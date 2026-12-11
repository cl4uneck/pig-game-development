# Опись машины для docs/team/machines.yaml (задача 0.7 M0, скилл machine-inventory). Windows 10/11.
# Запуск: powershell -ExecutionPolicy Bypass -File .agents\skills\machine-inventory\scripts\machine-inventory.ps1 -Label win-desktop -Owner S
# Печатает YAML-запись. Ничего не ставит и никуда не отправляет. Имя хоста и пользователя не собираем.
param(
  [Parameter(Mandatory = $true)][string]$Label,
  [Parameter(Mandatory = $true)][ValidateSet('S', 'O', 'C')][string]$Owner
)
$ErrorActionPreference = 'Stop'
function Q([string]$s) { '"' + (($s -replace '"', '') -replace '\s+', ' ').Trim() + '"' }

$os   = Get-CimInstance Win32_OperatingSystem
$cpu  = Get-CimInstance Win32_Processor | Select-Object -First 1
$gpus = Get-CimInstance Win32_VideoController
$ramGb = [math]::Round(($os.TotalVisibleMemorySize * 1KB) / 1GB)
$disk = Get-PSDrive -Name ($env:SystemDrive.TrimEnd(':'))
$ubr  = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').UBR

# AdapterRAM в WMI ограничен 4 ГБ; точный объём берём из реестра драйвера, если он есть.
$vram = 'unknown'
$reg = Get-ItemProperty 'HKLM:\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*' -ErrorAction SilentlyContinue |
  Where-Object { $_.'HardwareInformation.qwMemorySize' } | Select-Object -First 1
if ($reg) { $vram = '{0} GB' -f [math]::Round($reg.'HardwareInformation.qwMemorySize' / 1GB) }

@"
- label: $(Q $Label)
  owner: $(Q $Owner)
  collected_by: machine-inventory.ps1
  collected_on: "$(Get-Date -Format 'yyyy-MM-dd')"
  os: $(Q ("{0} build {1}.{2}" -f $os.Caption, $os.BuildNumber, $ubr))
  arch: $(Q $env:PROCESSOR_ARCHITECTURE)
  cpu: $(Q $cpu.Name)
  physical_cores: $($cpu.NumberOfCores)
  performance_cores: "n/a"
  ram_gb: $ramGb
  gpu: $(Q (($gpus | ForEach-Object { $_.Name }) -join ';'))
  vram: $(Q $vram)
  disk_free_gb: $([math]::Round($disk.Free / 1GB))
  has_display: true
  # Заполняет человек:
  at_or_below_reference_pc: null   # true, если не мощнее эталона (Windows 11, 6–8 ядер, 16 ГБ, класс RTX 3060)
  second_steam_account: null       # true, если на этой машине можно войти вторым аккаунтом Steam для кооп-тестов
  runner_candidate: null           # true, если машина может держать self-hosted раннер (включена днём, место на диске)
  notes: ""
"@
