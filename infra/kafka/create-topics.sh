#!/bin/bash
# Create the project's topics on Kafka or Redpanda (idempotent).
#
# Why a script: the same three topics must exist whichever broker runs, and auto-creation is
# off so a typo in a producer fails loudly instead of creating a stray topic.
#
# Usage: create-topics.sh <path-to-kafka-topics.sh | rpk>
set -euo pipefail

TOOL="$1"
BOOTSTRAP="${BOOTSTRAP:-kafka:9092}"

# name:partitions:cleanup.policy
# - positions: 6 partitions, keyed by vehicle_id so each bus stays ordered.
# - alerts:    3 partitions.
# - sim_control: compacted, holds the latest what-if settings (rain, breakdowns, speedup).
TOPICS=(
  "${TOPIC_POSITIONS}:6:delete"
  "${TOPIC_ALERTS}:3:delete"
  "${TOPIC_SIM_CONTROL}:1:compact"
)

for spec in "${TOPICS[@]}"; do
  IFS=: read -r name parts policy <<< "$spec"
  if [[ "$TOOL" == "rpk" ]]; then
    rpk -X brokers="$BOOTSTRAP" topic create "$name" -p "$parts" -c "cleanup.policy=$policy" \
      || echo "topic $name already exists"
  else
    "$TOOL" --bootstrap-server "$BOOTSTRAP" --create --if-not-exists \
      --topic "$name" --partitions "$parts" --replication-factor 1 \
      --config "cleanup.policy=$policy"
  fi
done

if [[ "$TOOL" == "rpk" ]]; then
  rpk -X brokers="$BOOTSTRAP" topic list
else
  "$TOOL" --bootstrap-server "$BOOTSTRAP" --list
fi
