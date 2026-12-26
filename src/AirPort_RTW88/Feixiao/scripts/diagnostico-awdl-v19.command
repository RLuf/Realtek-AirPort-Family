#!/bin/zsh
# Read-only capture. Does not load/unload kexts or change network settings.
set -u
script_dir="$(cd "$(dirname "$0")" && pwd)"
result_dir="${1:-${script_dir}/diagnostico-awdl-$(date +%Y%m%d-%H%M%S)}"
mkdir -p "$result_dir" || exit 1
print "Abre AirDrop en ambos dispositivos y prueba ambas direcciones durante estos 30 segundos."
sw_vers > "$result_dir/sistema.txt" 2>&1
uname -m >> "$result_dir/sistema.txt" 2>&1
ifconfig awdl0 > "$result_dir/awdl0-antes.txt" 2>&1
ioreg -r -c AirportRTW88 -l > "$result_dir/driver-antes.txt" 2>&1
kmutil showloaded --list-only 2>&1 | /usr/bin/grep -Ei 'rtw88|80211|skywalk' > "$result_dir/kexts.txt"
/usr/bin/dns-sd -includeAWDL -i awdl0 -t 30 -B _airdrop._tcp local. > "$result_dir/airdrop-browse.txt" 2>&1 &
browse_pid=$!
capture_pid=""
if (( EUID == 0 )); then
    /usr/sbin/tcpdump -i awdl0 -n -tttt -l 'ip6' > "$result_dir/ipv6-resumen.txt" 2>&1 &
    capture_pid=$!
else
    print "Captura IPv6 omitida: requiere ejecutar este diagnóstico con sudo." > "$result_dir/ipv6-resumen.txt"
fi
trap 'kill "$browse_pid" 2>/dev/null || true; [[ -n "$capture_pid" ]] && kill "$capture_pid" 2>/dev/null || true' EXIT INT TERM
sleep 30
kill "$browse_pid" 2>/dev/null || true
wait "$browse_pid" 2>/dev/null || true
if [[ -n "$capture_pid" ]]; then
    kill "$capture_pid" 2>/dev/null || true
    wait "$capture_pid" 2>/dev/null || true
fi
trap - EXIT INT TERM
ioreg -r -c AirportRTW88 -l > "$result_dir/driver-despues.txt" 2>&1
ifconfig awdl0 > "$result_dir/awdl0-despues.txt" 2>&1
ndp -an 2>&1 | /usr/bin/grep awdl > "$result_dir/vecinos-awdl.txt"
netstat -I awdl0 -b -n > "$result_dir/contadores-awdl.txt" 2>&1
/usr/bin/log show --last 3m --style compact --predicate 'process == "sharingd" OR (process == "kernel" AND eventMessage CONTAINS[c] "rtw88")' > "$result_dir/eventos.txt" 2>&1
print "Diagnóstico guardado en: $result_dir"
