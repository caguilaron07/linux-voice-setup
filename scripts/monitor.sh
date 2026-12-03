#!/usr/bin/env bash
# monitor.sh: sample CPU and memory of voice processes and flag non-localhost connections.
# Usage: scripts/monitor.sh <label> [pattern]   (Ctrl-C to stop; summary prints on exit)
# Writes results/raw/<label>-monitor.tsv (gitignored). Records process stats only, never audio.
set -euo pipefail
label="${1:?label required}"
pattern="${2:-whisper-server|kokoro|uvicorn|voicemode|voice-mode|banshee|Banshee|Handy|handy|pipecat|parakeet|speak-hook}"
repoDir="$(cd "$(dirname "$0")/.." && pwd)"
out="$repoDir/results/raw/$label-monitor.tsv"
mkdir -p "$(dirname "$out")"
printf 'time\tpid\tcpu\trss_mb\tcommand\n' > "$out"
remote="$repoDir/results/raw/$label-remote.txt"
: > "$remote"

summarize() {
  echo
  echo "== $label: per-process peak CPU % / peak RSS MB / mean CPU %"
  awk -F'\t' 'NR>1 {k=$5; n[k]++; s[k]+=$3; if ($3>c[k]) c[k]=$3; if ($4>m[k]) m[k]=$4}
    END {for (k in n) printf "%-40s peakCPU=%5.1f  peakRSS=%7.1f  meanCPU=%5.1f\n", substr(k,1,40), c[k], m[k], s[k]/n[k]}' "$out"
  echo "== non-localhost TCP connections seen (should be empty):"
  sort -u "$remote" || true
}
trap summarize EXIT

while true; do
  now="$(date +%H:%M:%S)"
  pids="$(pgrep -f "$pattern" || true)"
  for pid in $pids; do
    [[ "$(ps -o comm= -p "$pid" 2>/dev/null)" == *claude ]] && continue
    line="$(ps -o pid=,%cpu=,rss=,comm= -p "$pid" 2>/dev/null)" || continue
    read -r p cpu rss comm <<<"$line"
    printf '%s\t%s\t%s\t%.1f\t%s\n' "$now" "$p" "$cpu" "$(echo "$rss/1024" | bc -l)" "$(basename "$comm")" >> "$out"
    lsof -nP -a -p "$pid" -iTCP -sTCP:ESTABLISHED 2>/dev/null \
      | awk 'NR>1 {print $9}' | grep -vE '(127\.0\.0\.1|\[::1\]|localhost):[0-9]+->(127\.0\.0\.1|\[::1\]|localhost)' \
      | sed "s/^/$(basename "$comm")[$p] /" >> "$remote" || true
  done
  sleep 2
done
