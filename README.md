# Kubernetes Deployment Set

A complete, working Docker and Kubernetes deployment for a small sample
service, built the way I would ship a real backend or AI service:
probes that match the code, config and secrets injected through the
environment, resource requests the autoscaler can actually use, a
non-root read-only container, a network policy that defaults to deny,
and dev/prod overlays instead of copy-pasted manifests.

The sample service is a tiny task API in pure Python standard library
(zero dependencies), so the deployment surface is the star and nothing
in the image can break on a package install. A validator script checks
the wiring between the manifests and the code, so the two cannot drift
apart silently.

## Architecture

```
                        Ingress (nginx, task-api.example.com)
                                   |
                                   v
                          Service task-api :80
                                   |  targetPort: http (8080)
              +--------------------+--------------------+
              v                    v                    v
        Pod task-api         Pod task-api         Pod task-api ...
        (container :8080)    (container :8080)    HPA scales 2 -> 6
              ^                    ^
              | envFrom            | envFrom
        ConfigMap            Secret (optional,
        task-api-config      placeholder example only)

        NetworkPolicy: ingress only from ingress-nginx + same namespace,
        egress DNS only. Everything else denied.
        Probes: liveness GET /healthz, readiness GET /readyz.
```

## The service

`app/server.py` is a threaded HTTP server with an in-memory store
(state resets on restart by design; persistence is out of scope here).

| Route | What it does |
| --- | --- |
| `GET /healthz` | Liveness probe target, returns `{"status": "ok"}` |
| `GET /readyz` | Readiness probe target, returns `{"status": "ready"}` |
| `GET /` | Service name and route list |
| `GET /api/info` | Config from the environment; reports only whether `API_KEY` is set, never its value |
| `GET /api/tasks` | List tasks |
| `POST /api/tasks` | Create a task, body `{"title": "..."}` |
| `GET /api/tasks/<id>` | Fetch one task |
| `PATCH /api/tasks/<id>` | Update `title` and/or `done` |
| `DELETE /api/tasks/<id>` | Delete a task |

Configuration is read from environment variables (`PORT`, `APP_NAME`,
`APP_ENV`, `LOG_LEVEL`, optional `API_KEY`), which is exactly how the
ConfigMap and Secret inject values in Kubernetes.

## Run locally

No dependencies to install. Python 3.10+ is enough.

```bash
python3 -m app.server            # listens on :8080, or $PORT
curl http://127.0.0.1:8080/healthz
curl -X POST http://127.0.0.1:8080/api/tasks \
  -H 'Content-Type: application/json' -d '{"title":"ship the deployment"}'
curl http://127.0.0.1:8080/api/tasks
```

Real output from a local run:

```
$ curl -s http://127.0.0.1:18080/healthz
{"status": "ok"}
$ curl -s http://127.0.0.1:18080/readyz
{"status": "ready"}
$ curl -s -X POST http://127.0.0.1:18080/api/tasks \
    -H 'Content-Type: application/json' -d '{"title":"ship the deployment"}'
{"id": 1, "title": "ship the deployment", "done": false}
$ curl -s http://127.0.0.1:18080/api/info
{"app_name": "task-api", "app_env": "local", "log_level": "info", "api_key_configured": false, "uptime_seconds": 1.012, "task_count": 1}
```

## Run with Docker

The `Dockerfile` is a multi-stage build on `python:3.12-slim`: the
build stage byte-compiles the source so syntax errors fail the build,
and the runtime stage runs as non-root UID 10001 with a `HEALTHCHECK`
that hits the same `/healthz` route as the Kubernetes liveness probe.

```bash
docker build -t task-api:1.0.0 .
docker run --rm -p 8080:8080 task-api:1.0.0
curl http://127.0.0.1:8080/healthz
```

## Deploy to Kubernetes

With Kustomize (built into `kubectl`), pick an overlay:

```bash
kubectl apply -k k8s/overlays/dev     # 1 replica, small resources, debug logs
kubectl apply -k k8s/overlays/prod    # 3 replicas, larger resources, HPA 3-10
kubectl -n task-api get pods,svc,ingress,hpa
kubectl -n task-api port-forward svc/task-api 8080:80
curl http://127.0.0.1:8080/healthz
```

Or apply the base directly with `kubectl apply -k k8s/base`. Before a
real deploy: push the image to your registry and set the image name in
`k8s/base/kustomization.yaml`, change the Ingress host and class to
match your cluster, and create the real secret out of band:

```bash
kubectl -n task-api create secret generic task-api-secrets \
  --from-literal=API_KEY='<your real key>'
```

The Deployment mounts that secret as optional, so the service also runs
without it.

## Manifest by manifest

| File | Purpose |
| --- | --- |
| `k8s/base/namespace.yaml` | `task-api` namespace with Pod Security Standards labels (baseline enforced, restricted audited) |
| `k8s/base/deployment.yaml` | 2 replicas, rolling update with `maxUnavailable: 0`, pinned image tag, CPU/memory requests and limits, liveness/readiness probes, non-root UID 10001, read-only root filesystem, all capabilities dropped, seccomp `RuntimeDefault` |
| `k8s/base/service.yaml` | ClusterIP service, port 80 to the named container port `http` |
| `k8s/base/configmap.yaml` | Non-sensitive config (`APP_NAME`, `APP_ENV`, `LOG_LEVEL`, `PORT`) injected via `envFrom` |
| `k8s/base/secret.example.yaml` | Placeholder-only example, deliberately excluded from the kustomization so it is never applied |
| `k8s/base/ingress.yaml` | NGINX ingress for `task-api.example.com` routing to the service |
| `k8s/base/hpa.yaml` | `autoscaling/v2` HPA, 2-6 replicas on CPU 70% / memory 80% of requests, 5-minute scale-down stabilization |
| `k8s/base/networkpolicy.yaml` | Default-deny: ingress only from the ingress controller namespace and the same namespace, egress DNS only |
| `k8s/base/kustomization.yaml` | Base resources, shared labels, pinned image tag |
| `k8s/overlays/dev/` | 1 replica, halved resources, `APP_ENV=dev`, debug logging, HPA capped at 2 |
| `k8s/overlays/prod/` | 3 replicas, doubled resources, HPA 3-10 |

## Validate and test

`scripts/validate_manifests.py` checks every manifest without needing a
cluster: probe paths match the routes defined in `app/server.py`,
selectors match pod labels across Deployment, Service and
NetworkPolicy, requests and limits are present, the image tag is
pinned and never `latest`, pods run non-root with a read-only root
filesystem, the Ingress and HPA point at objects that exist, the
example Secret holds placeholders only and is not applied by the base,
and every kustomization path exists. It uses PyYAML when available and
falls back to minimal text checks on a bare Python install.

```bash
python3 scripts/validate_manifests.py
python3 -m unittest discover -s tests -v
# or: make validate / make test
```

Real output:

```
$ python3 scripts/validate_manifests.py
PASS  k8s/base/configmap.yaml has apiVersion/kind/metadata.name
PASS  k8s/base/deployment.yaml has apiVersion/kind/metadata.name
PASS  k8s/base/hpa.yaml has apiVersion/kind/metadata.name
PASS  k8s/base/ingress.yaml has apiVersion/kind/metadata.name
PASS  k8s/base/kustomization.yaml has apiVersion/kind/metadata.name
PASS  k8s/base/namespace.yaml has apiVersion/kind/metadata.name
PASS  k8s/base/networkpolicy.yaml has apiVersion/kind/metadata.name
PASS  k8s/base/secret.example.yaml has apiVersion/kind/metadata.name
PASS  k8s/base/service.yaml has apiVersion/kind/metadata.name
PASS  k8s/overlays/dev/configmap-patch.yaml has apiVersion/kind/metadata.name
PASS  k8s/overlays/dev/deployment-patch.yaml has apiVersion/kind/metadata.name
PASS  k8s/overlays/dev/hpa-patch.yaml has apiVersion/kind/metadata.name
PASS  k8s/overlays/dev/kustomization.yaml has apiVersion/kind/metadata.name
PASS  k8s/overlays/prod/deployment-patch.yaml has apiVersion/kind/metadata.name
PASS  k8s/overlays/prod/hpa-patch.yaml has apiVersion/kind/metadata.name
PASS  k8s/overlays/prod/kustomization.yaml has apiVersion/kind/metadata.name
PASS  deployment replicas >= 1
PASS  rolling update with maxUnavailable 0
PASS  deployment selector matches pod template labels
PASS  service selector matches pod template labels
PASS  networkpolicy podSelector matches pod template labels
PASS  liveness probe path == service health route (/healthz)
PASS  readiness probe path == service ready route (/readyz)
PASS  probe port names a declared container port
PASS  service targetPort names a declared container port
PASS  configmap PORT matches a container port
PASS  resource requests set for cpu and memory
PASS  resource limits set for cpu and memory
PASS  image tag pinned and not latest (task-api:1.0.0)
PASS  pod securityContext runs non-root with a fixed UID
PASS  container: non-root, no privilege escalation, read-only root fs, all capabilities dropped
PASS  deployment loads the configmap via envFrom
PASS  deployment mounts the example secret as optional
PASS  example secret holds placeholder values only
PASS  ingress backend points at the service and its named port
PASS  hpa targets the deployment with a sane replica range
PASS  networkpolicy restricts both ingress and egress
PASS  all namespaced objects live in namespace task-api
PASS  k8s/base/kustomization.yaml resource/patch paths exist
PASS  base kustomization does not apply the example secret
PASS  k8s/overlays/dev/kustomization.yaml resource/patch paths exist
PASS  k8s/overlays/prod/kustomization.yaml resource/patch paths exist

42/42 checks passed
```

```
$ python3 -m unittest discover -s tests -v
test_create_requires_title (test_service.ServiceTest.test_create_requires_title) ... ok
test_health_and_ready (test_service.ServiceTest.test_health_and_ready) ... ok
test_info_reports_config_without_secret_value (test_service.ServiceTest.test_info_reports_config_without_secret_value) ... ok
test_missing_task_is_404 (test_service.ServiceTest.test_missing_task_is_404) ... ok
test_root_lists_routes (test_service.ServiceTest.test_root_lists_routes) ... ok
test_task_crud_round_trip (test_service.ServiceTest.test_task_crud_round_trip) ... ok
test_unknown_route_is_404 (test_service.ServiceTest.test_unknown_route_is_404) ... ok
test_every_manifest_file_is_checked (test_validator.ValidatorTest.test_every_manifest_file_is_checked) ... ok
test_validator_covers_the_wiring_checks (test_validator.ValidatorTest.test_validator_covers_the_wiring_checks) ... ok
test_validator_passes_on_repo_manifests (test_validator.ValidatorTest.test_validator_passes_on_repo_manifests) ... ok

----------------------------------------------------------------------
Ran 10 tests in 0.823s

OK
```

The service tests run the real HTTP server on an ephemeral port and
talk to it over a socket, including a full create, read, update, delete
round trip. The validator tests run the script against the real
manifests and confirm every manifest file is covered.

## Honest limits

- The store is in memory: each replica has its own task list and state
  resets on restart. A real service would put state in a database and
  keep pods stateless, which is what makes the HPA safe here in spirit.
- The Ingress assumes an NGINX controller and a placeholder host.
- The image name `task-api:1.0.0` has no registry prefix; point it at
  your registry before deploying to a remote cluster.
- Manifests are validated statically by the script above. Run
  `kubectl apply --dry-run=server -k k8s/overlays/prod` against your
  cluster for admission-level validation before a real rollout.

## License

MIT. Copyright (c) 2026 Aryanmouli Cherupalli. See [LICENSE](LICENSE).
