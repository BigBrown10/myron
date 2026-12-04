#!/bin/sh
# run-scoped Ollama watchdog: if :11434 stops answering, restart ollama serve
while true; do
  if ! curl -s --max-time 4 localhost:11434/api/tags >/dev/null 2>&1; then
    echo "$(date +%H:%M:%S) ollama down - restarting" 
    (ollama.exe serve >> /c/Users/edogu/myron/results/ollama_watch.log 2>&1 &)
    sleep 12
  fi
  sleep 20
done
