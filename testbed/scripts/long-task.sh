#!/usr/bin/env bash
# Simulates a slow tool run (about 30 s) for the "speak during a long tool run" test.
set -euo pipefail
for i in $(seq 1 6); do echo "step $i/6"; sleep 5; done
echo "long-task done"
