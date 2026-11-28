#!/usr/bin/env bash
# =============================================================================
# k8s_up.sh — Despliega la nube privada en Kubernetes local (Docker Desktop o kind).
#
#   ./scripts/k8s_up.sh            build de imágenes + kubectl apply -k
#   KIND=1 ./scripts/k8s_up.sh     además carga las imágenes en el clúster kind
#   ./scripts/k8s_up.sh down       elimina el namespace minsa
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ "${1:-}" == "down" ]]; then
  kubectl delete namespace minsa --ignore-not-found
  exit 0
fi

docker build -f services/python.Dockerfile -t minsa-python:2.0 .
docker build -t minsa-realtime:2.0 services/realtime-gateway
if [[ "${KIND:-0}" == "1" ]]; then
  kind load docker-image minsa-python:2.0 minsa-realtime:2.0
fi

# El HPA necesita la API metrics.k8s.io. Docker Desktop y kind no traen metrics-server;
# EKS/GKE/AKS sí, así que solo se instala si falta.
if ! kubectl get apiservice v1beta1.metrics.k8s.io >/dev/null 2>&1; then
  kubectl apply -f k8s/addons/metrics-server.yaml
fi

kubectl apply -k k8s/overlays/dev
for sts in postgres-dw postgres-catalog rabbitmq seaweedfs; do
  kubectl -n minsa rollout status "statefulset/$sts" --timeout=180s
done
# Los servicios reinician mientras la infraestructura arranca (esperan bucket/colas): normal.
kubectl -n minsa wait --for=condition=Available deployment --all --timeout=420s
kubectl -n minsa get pods -o wide
kubectl -n minsa get hpa

cat <<'EOF'

Acceso (sin ingress controller):
  kubectl -n minsa port-forward svc/api-service 8000:8000
  kubectl -n minsa port-forward svc/realtime-gateway 8090:8090      -> http://localhost:8090/ws-demo/
  kubectl -n minsa port-forward svc/rabbitmq 15672:15672
  kubectl -n minsa port-forward svc/consul 8500:8500

Pipeline de punta a punta contra el clúster:
  API=http://localhost:8000 ./scripts/demo_private_cloud.sh run
EOF
