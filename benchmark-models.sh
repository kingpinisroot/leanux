#!/usr/bin/env bash
set -Eeuo pipefail

API_URL="https://api.groq.com/openai/v1/chat/completions"

MODELS=(
    "qwen/qwen3.8-27b"
    "openai/gpt-oss-20b"
)

TASK_NAMES=(
    "find_logs"
    "python_processes"
    "largest_directories"
    "docker_packages"
    "ram_usage"
)

PROMPTS=(
    "Finde alle Dateien mit der Endung .log, die größer als 10 MB sind."
    "Zeige alle laufenden Python-Prozesse."
    "Zeige die zehn größten Verzeichnisse direkt in meinem Home-Verzeichnis, absteigend sortiert nach Größe."
    "Liste alle installierten Ubuntu-Pakete auf, deren Name docker enthält."
    "Zeige die aktuelle RAM-Auslastung in menschenlesbarem Format."
)

SYSTEM_PROMPT="You are Leanux QuickCommand. Convert the request into exactly one valid Bash command. No Markdown, no explanations, no alternatives. Never execute commands. Prefer standard Ubuntu tools."

if [[ -z "${GROQ_API_KEY:-}" ]]; then
    echo "FEHLER: GROQ_API_KEY fehlt."
    exit 1
fi

if ! command -v jq >/dev/null 2>&1; then
    echo "FEHLER: jq fehlt. Installation: sudo apt install jq"
    exit 1
fi

mkdir -p "$PWD/benchmark-results"
OUT_DIR=$(mktemp -d "$PWD/benchmark-results/run-$(date +%Y%m%d-%H%M%S)-XXXXXX")
RAW_DIR="$OUT_DIR/raw"
CSV="$OUT_DIR/results.csv"
mkdir -p "$RAW_DIR"

printf '%s\n' \
'model,task,run,http_status,total_seconds,queue_seconds,inference_seconds,finish_reason,command' \
> "$CSV"

echo "=========================================="
echo " LEANUX MODEL CHAMPIONSHIP"
echo "=========================================="
echo "Modelle: ${#MODELS[@]}"
echo "Aufgaben: ${#TASK_NAMES[@]}"
echo "Wiederholungen: 5"
echo "Gesamt: 50 Requests"
echo "=========================================="

TOTAL=0
SUCCESS=0
FAILED=0

for model in "${MODELS[@]}"; do
    echo
    echo "##########################################"
    echo "MODEL: $model"
    echo "##########################################"

    for i in "${!TASK_NAMES[@]}"; do
        task="${TASK_NAMES[$i]}"
        prompt="${PROMPTS[$i]}"

        for run in {1..5}; do
            TOTAL=$((TOTAL + 1))

            payload=$(jq -n \
                --arg model "$model" \
                --arg system "$SYSTEM_PROMPT" \
                --arg prompt "$prompt" \
                '{
                    model: $model,
                    messages: [
                        {role: "system", content: $system},
                        {role: "user", content: $prompt}
                    ],
                    temperature: 0.1,
                    max_tokens: 128,
                    stream: false
                }')

            safe_model="${model//\//_}"
            raw_file="$RAW_DIR/${safe_model}_${task}_${run}.json"

            metrics=$(printf 'Authorization: Bearer %s\n' "$GROQ_API_KEY" | curl -sS \
                --connect-timeout 10 \
                --max-time 45 \
                -o "$raw_file" \
                -w '%{http_code}\t%{time_total}' \
                "$API_URL" \
                -H @- \
                -H "Content-Type: application/json" \
                -d "$payload" || true)

            http_status="${metrics%%$'\t'*}"
            total_time="${metrics#*$'\t'}"

            if [[ "$http_status" == "$metrics" ]]; then
                http_status="000"
                total_time="0"
            fi

            if [[ -s "$raw_file" ]] && jq -e . "$raw_file" >/dev/null 2>&1; then
                queue=$(jq -r '.usage.queue_time // ""' "$raw_file")
                inference=$(jq -r '.usage.total_time // .usage.completion_time // ""' "$raw_file")
                finish=$(jq -r '.choices[0].finish_reason // ""' "$raw_file")
                command=$(jq -r '.choices[0].message.content // ""' "$raw_file")
            else
                queue=""
                inference=""
                finish=""
                command=""
            fi

            jq -rn \
                --arg model "$model" \
                --arg task "$task" \
                --arg run "$run" \
                --arg status "$http_status" \
                --arg total "$total_time" \
                --arg queue "$queue" \
                --arg inference "$inference" \
                --arg finish "$finish" \
                --arg command "$command" \
                '[$model,$task,$run,$status,$total,$queue,$inference,$finish,$command] | @csv' \
                >> "$CSV"

            if [[ "$http_status" == "200" && -n "$command" && "$finish" == "stop" ]]; then
                SUCCESS=$((SUCCESS + 1))
                printf '[%02d/50] %-12s %-20s #%s | %s s | %s\n' \
                    "$TOTAL" "$safe_model" "$task" "$run" "$total_time" "$command"
            else
                FAILED=$((FAILED + 1))
                printf '[%02d/50] %-12s %-20s #%s | HTTP %s | %s\n' \
                    "$TOTAL" "$safe_model" "$task" "$run" "$http_status" "$finish"
            fi
        done
    done
done

echo
echo "=========================================="
echo " BENCHMARK ABGESCHLOSSEN"
echo "=========================================="
echo "Requests:  $TOTAL"
echo "Erfolgreich: $SUCCESS"
echo "Fehler:    $FAILED"
echo "CSV:       $CSV"
echo "Rohdaten:  $RAW_DIR/"
echo "=========================================="
