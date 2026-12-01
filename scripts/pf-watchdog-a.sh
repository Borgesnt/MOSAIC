#!/usr/bin/env bash
# Watchdog: mantém o port-forward do Prometheus alive (cluster A: 9091).
# Executa em loop infinito; matar com SIGTERM.
while true; do
  if ! curl -s --max-time 5 http://127.0.0.1:9091/-/ready >/dev/null 2>&1; then
    echo "[$(date -u +%FT%TZ)] port-forward A DOWN, reiniciando..." >&2
    kill $(lsof -ti:9091) 2>/dev/null || true
    sleep 2
    cat > /tmp/pf-a.sh << 'EOF'
#!/bin/bash
exec kubectl --context kind-mosaic-a port-forward -n monitoring svc/kps-kube-prometheus-stack-prometheus 9091:9090
EOF
    chmod +x /tmp/pf-a.sh
    nohup setsid /tmp/pf-a.sh > /tmp/pf-a.log 2>&1 &
    sleep 5
  fi
  sleep 120
done
