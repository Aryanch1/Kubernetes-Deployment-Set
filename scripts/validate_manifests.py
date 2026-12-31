#!/usr/bin/env python3
"""Validate every Kubernetes manifest in this repo, without a cluster.

Checks go beyond "is it YAML": they verify the wiring that usually breaks
a first deployment.

  * every manifest parses and carries apiVersion / kind / metadata.name
  * probe paths match the health routes defined in app/server.py
  * Deployment selector, Service selector and NetworkPolicy podSelector
    all match the pod template labels
  * resource requests and limits are present (the HPA needs requests)
  * the image tag is pinned, never "latest"
  * pods run non-root with a read-only root filesystem and dropped caps
  * Ingress backend and HPA target point at objects that exist
  * the example Secret contains placeholders only, and is not applied
    by the base kustomization
  * kustomization resource and patch paths exist on disk

Uses PyYAML when available. Without it, falls back to a minimal text
check so the script still runs on a bare Python install (the fallback
covers probe paths, image tag and non-root flags, and says so).

Exit code 0 means every check passed.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
K8S = ROOT / "k8s"
SERVER = ROOT / "app" / "server.py"

RESULTS = []


def check(ok, label):
    RESULTS.append((bool(ok), label))
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    return bool(ok)


def health_routes():
    text = SERVER.read_text(encoding="utf-8")
    health = re.search(r'HEALTH_PATH\s*=\s*"([^"]+)"', text).group(1)
    ready = re.search(r'READY_PATH\s*=\s*"([^"]+)"', text).group(1)
    return health, ready


def manifest_files():
    return sorted(K8S.rglob("*.yaml"))


def validate_with_yaml(yaml):
    docs = {}  # (relative path) -> parsed document
    for path in manifest_files():
        rel = path.relative_to(ROOT).as_posix()
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            check(False, f"{rel} parses as YAML ({exc})")
            continue
        docs[rel] = doc
        check(isinstance(doc, dict) and doc.get("apiVersion")
              and doc.get("kind") and (doc.get("metadata") or {}).get("name")
              if doc.get("kind") != "Kustomization"
              else isinstance(doc, dict) and doc.get("kind") == "Kustomization",
              f"{rel} has apiVersion/kind/metadata.name")

    base = {Path(rel).name: doc for rel, doc in docs.items()
            if "/base/" in rel}
    deploy = base["deployment.yaml"]
    service = base["service.yaml"]
    configmap = base["configmap.yaml"]
    secret = base["secret.example.yaml"]
    ingress = base["ingress.yaml"]
    hpa = base["hpa.yaml"]
    netpol = base["networkpolicy.yaml"]
    namespace = base["namespace.yaml"]

    health, ready = health_routes()
    pod_spec = deploy["spec"]["template"]["spec"]
    pod_labels = deploy["spec"]["template"]["metadata"]["labels"]
    container = pod_spec["containers"][0]

    check(deploy["spec"]["replicas"] >= 1, "deployment replicas >= 1")
    strategy = deploy["spec"]["strategy"]
    check(strategy["type"] == "RollingUpdate"
          and strategy["rollingUpdate"]["maxUnavailable"] == 0,
          "rolling update with maxUnavailable 0")

    selector = deploy["spec"]["selector"]["matchLabels"]
    check(all(pod_labels.get(k) == v for k, v in selector.items()),
          "deployment selector matches pod template labels")
    svc_selector = service["spec"]["selector"]
    check(all(pod_labels.get(k) == v for k, v in svc_selector.items()),
          "service selector matches pod template labels")
    np_selector = netpol["spec"]["podSelector"]["matchLabels"]
    check(all(pod_labels.get(k) == v for k, v in np_selector.items()),
          "networkpolicy podSelector matches pod template labels")

    check(container["livenessProbe"]["httpGet"]["path"] == health,
          f"liveness probe path == service health route ({health})")
    check(container["readinessProbe"]["httpGet"]["path"] == ready,
          f"readiness probe path == service ready route ({ready})")
    port_names = {p["name"]: p["containerPort"] for p in container["ports"]}
    check(container["livenessProbe"]["httpGet"]["port"] in port_names,
          "probe port names a declared container port")
    check(service["spec"]["ports"][0]["targetPort"] in port_names,
          "service targetPort names a declared container port")
    check(int(configmap["data"]["PORT"]) in port_names.values(),
          "configmap PORT matches a container port")

    resources = container["resources"]
    check(all(resources["requests"].get(k) for k in ("cpu", "memory")),
          "resource requests set for cpu and memory")
    check(all(resources["limits"].get(k) for k in ("cpu", "memory")),
          "resource limits set for cpu and memory")

    image = container["image"]
    tag = image.rsplit(":", 1)[-1] if ":" in image else ""
    check(bool(tag) and tag != "latest",
          f"image tag pinned and not latest ({image})")

    pod_sc = pod_spec["securityContext"]
    ctr_sc = container["securityContext"]
    check(pod_sc.get("runAsNonRoot") is True and pod_sc.get("runAsUser", 0) > 0,
          "pod securityContext runs non-root with a fixed UID")
    check(ctr_sc.get("runAsNonRoot") is True
          and ctr_sc.get("allowPrivilegeEscalation") is False
          and ctr_sc.get("readOnlyRootFilesystem") is True
          and "ALL" in ctr_sc["capabilities"]["drop"],
          "container: non-root, no privilege escalation, "
          "read-only root fs, all capabilities dropped")

    env_refs = {ref.get("configMapRef", {}).get("name")
                for ref in container["envFrom"]}
    check(configmap["metadata"]["name"] in env_refs,
          "deployment loads the configmap via envFrom")
    secret_refs = [ref["secretRef"] for ref in container["envFrom"]
                   if "secretRef" in ref]
    check(secret_refs and secret_refs[0]["name"] == secret["metadata"]["name"]
          and secret_refs[0].get("optional") is True,
          "deployment mounts the example secret as optional")
    placeholder = all("CHANGE_ME" in str(v) or "PLACEHOLDER" in str(v)
                      for v in secret.get("stringData", {}).values())
    check(placeholder and bool(secret.get("stringData")),
          "example secret holds placeholder values only")

    backend = ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]
    check(backend["service"]["name"] == service["metadata"]["name"]
          and backend["service"]["port"]["name"]
          == service["spec"]["ports"][0]["name"],
          "ingress backend points at the service and its named port")
    check(hpa["spec"]["scaleTargetRef"]["name"] == deploy["metadata"]["name"]
          and hpa["spec"]["minReplicas"] <= hpa["spec"]["maxReplicas"],
          "hpa targets the deployment with a sane replica range")
    check(set(netpol["spec"]["policyTypes"]) == {"Ingress", "Egress"},
          "networkpolicy restricts both ingress and egress")

    ns_name = namespace["metadata"]["name"]
    namespaced = [deploy, service, configmap, secret, ingress, hpa, netpol]
    check(all(d["metadata"].get("namespace") == ns_name for d in namespaced),
          f"all namespaced objects live in namespace {ns_name}")

    for rel, doc in docs.items():
        if doc.get("kind") != "Kustomization":
            continue
        folder = (ROOT / rel).parent
        entries = list(doc.get("resources") or [])
        entries += [p["path"] for p in doc.get("patches") or [] if "path" in p]
        missing = [e for e in entries if not (folder / e).exists()]
        check(not missing, f"{rel} resource/patch paths exist"
              + (f" (missing: {missing})" if missing else ""))
        if "/base/" in rel:
            check("secret.example.yaml" not in (doc.get("resources") or []),
                  "base kustomization does not apply the example secret")


def validate_fallback():
    """Minimal text checks when PyYAML is not installed."""
    print("NOTE  PyYAML not available, running minimal text checks only")
    health, ready = health_routes()
    deploy = (K8S / "base" / "deployment.yaml").read_text(encoding="utf-8")
    check(f"path: {health}" in deploy, f"liveness probe path is {health}")
    check(f"path: {ready}" in deploy, f"readiness probe path is {ready}")
    check(":latest" not in deploy, "image tag is not latest")
    check("runAsNonRoot: true" in deploy, "runAsNonRoot is set")
    check("readOnlyRootFilesystem: true" in deploy,
          "readOnlyRootFilesystem is set")
    for path in manifest_files():
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        check("apiVersion:" in text and "kind:" in text,
              f"{rel} declares apiVersion and kind")


def main():
    try:
        import yaml
    except ImportError:
        validate_fallback()
    else:
        validate_with_yaml(yaml)
    failed = [label for ok, label in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        print("FAILED:")
        for label in failed:
            print(f"  - {label}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
