#!/usr/bin/env bash
# Опись машины для docs/team/machines.yaml (задача 0.7 M0, скилл machine-inventory). macOS и Linux.
# Запуск: bash .agents/skills/machine-inventory/scripts/machine-inventory.sh <метка-машины> <владелец S|L|C>
# Печатает YAML-запись в stdout. Ничего не ставит и никуда не отправляет.
# Имя хоста, серийный номер и имя пользователя не собираем: в репозиторий они не нужны.
set -euo pipefail

label="${1:?нужна метка машины, например oleksandr-mac}"
owner="${2:?нужен владелец: S, L или C}"

yaml_str() { printf '"%s"' "$(printf '%s' "$1" | tr -d '"' | tr '\n' ' ' | sed 's/  */ /g; s/ $//')"; }

os="$(uname -s)"
case "$os" in
  Darwin)
    os_name="macOS $(sw_vers -productVersion) ($(sw_vers -buildVersion))"
    arch="$(uname -m)"
    cpu="$(sysctl -n machdep.cpu.brand_string)"
    cores="$(sysctl -n hw.physicalcpu)"
    perf="$(sysctl -n hw.perflevel0.physicalcpu 2>/dev/null || echo "")"
    ram_gb=$(( $(sysctl -n hw.memsize) / 1024 / 1024 / 1024 ))
    gpu="$(system_profiler SPDisplaysDataType 2>/dev/null | awk -F': ' '/Chipset Model/{print $2}' | paste -sd ';' -)"
    gpu_cores="$(system_profiler SPDisplaysDataType 2>/dev/null | awk -F': ' '/Total Number of Cores/{print $2}' | head -1)"
    [ -n "$gpu_cores" ] && gpu="$gpu, $gpu_cores GPU cores"
    vram="unified memory"
    disk_free_gb="$(df -g / | awk 'NR==2{print $4}')"
    ;;
  Linux)
    . /etc/os-release
    os_name="${PRETTY_NAME:-Linux} (kernel $(uname -r))"
    arch="$(uname -m)"
    cpu="$(awk -F': ' '/model name/{print $2; exit}' /proc/cpuinfo)"
    cores="$(lscpu -p=core 2>/dev/null | grep -v '^#' | sort -u | wc -l | tr -d ' ')"
    perf=""
    ram_gb=$(( $(awk '/MemTotal/{print $2}' /proc/meminfo) / 1024 / 1024 ))
    if command -v nvidia-smi >/dev/null 2>&1; then
      gpu="$(nvidia-smi --query-gpu=name --format=csv,noheader | paste -sd ';' -)"
      vram="$(nvidia-smi --query-gpu=memory.total --format=csv,noheader | head -1)"
    else
      gpu="$(lspci 2>/dev/null | awk -F': ' '/VGA|3D/{print $2}' | paste -sd ';' -)"
      vram="unknown"
    fi
    disk_free_gb="$(df -BG / | awk 'NR==2{gsub("G","",$4); print $4}')"
    ;;
  *) echo "unsupported OS: $os (Windows: .agents/skills/machine-inventory/scripts/machine-inventory.ps1)" >&2; exit 2 ;;
esac

has_display="true"
if [ "$os" = Linux ] && [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then has_display="false"; fi

cat <<EOF
- label: $(yaml_str "$label")
  owner: $(yaml_str "$owner")
  collected_by: machine-inventory.sh
  collected_on: "$(date +%Y-%m-%d)"
  os: $(yaml_str "$os_name")
  arch: $(yaml_str "$arch")
  cpu: $(yaml_str "$cpu")
  physical_cores: $cores
  performance_cores: $(yaml_str "${perf:-n/a}")
  ram_gb: $ram_gb
  gpu: $(yaml_str "$gpu")
  vram: $(yaml_str "$vram")
  disk_free_gb: $disk_free_gb
  has_display: $has_display
  # Заполняет человек:
  at_or_below_reference_pc: null   # true, если не мощнее эталона (Windows 11, 6–8 ядер, 16 ГБ, класс RTX 3060)
  second_steam_account: null       # true, если на этой машине можно войти вторым аккаунтом Steam для кооп-тестов
  runner_candidate: null           # true, если машина может держать self-hosted раннер (включена днём, место на диске)
  notes: ""
EOF
