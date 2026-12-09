#!/usr/bin/env bash
# Start the API and the Streamlit UI together; Ctrl+C stops both.
set -euo pipefail
cd "$(dirname "$0")"

uv run uvicorn spotify_utils.api.main:app --host 127.0.0.1 --port 8000 --reload &
API_PID=$!
trap 'kill $API_PID 2>/dev/null' EXIT INT TERM

uv run streamlit run ui/app.py --server.address 127.0.0.1 --server.port 8501
