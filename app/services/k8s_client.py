import os
from typing import Any, Dict, List, Optional

from kubernetes import client, config
from kubernetes.client.rest import ApiException

from app.services.simulated_k8s import SimulatedKubernetesCluster


def _parse_cpu_mcores(cpu_str: str) -> float:
    """Normalise one Kubernetes CPU quantity string to millicores.

    The n and u suffixes scale up, m is already millicores, and a bare
    number is whole cores. Raises ValueError on a malformed string, which
    the callers already catch beside ApiException.
    """
    if cpu_str.endswith("n"):
        # Convert nanocores to millicores
        return int(cpu_str[:-1]) / 1000000
    if cpu_str.endswith("u"):
        # Convert microcores to millicores
        return int(cpu_str[:-1]) / 1000
    if cpu_str.endswith("m"):
        # Already in millicores
        return int(cpu_str[:-1])
    # Cores to millicores
    return float(cpu_str) * 1000


def _parse_memory_bytes(mem_str: str) -> int:
    """Normalise one Kubernetes memory quantity string to bytes.

    Ki, Mi, Gi, Ti and Pi scale up by powers of 1024, the decimal SI
    suffixes K, M, G, T, P and E scale up by powers of 1000, and a bare
    number is already bytes. Raises ValueError on a malformed string,
    which the callers already catch beside ApiException.
    """
    if mem_str.endswith("Ki"):
        return int(mem_str[:-2]) * 1024
    if mem_str.endswith("Mi"):
        return int(mem_str[:-2]) * 1024 * 1024
    if mem_str.endswith("Gi"):
        return int(mem_str[:-2]) * 1024 * 1024 * 1024
    if mem_str.endswith("Ti"):
        return int(mem_str[:-2]) * 1024 * 1024 * 1024 * 1024
    if mem_str.endswith("Pi"):
        return int(mem_str[:-2]) * 1024 * 1024 * 1024 * 1024 * 1024
    # Decimal SI suffixes (powers of 1000), the other form Kubernetes
    # accepts beside the binary suffixes above.
    for suffix, power in (("E", 6), ("P", 5), ("T", 4), ("G", 3), ("M", 2), ("K", 1)):
        if mem_str.endswith(suffix):
            return int(float(mem_str[:-1]) * 1000**power)
    # Assume bytes
    return int(mem_str)


class KubernetesClient:
    def __init__(self):
        self.api_client = None
        self.metrics_api = None
        self.simulated_cluster = None
        self.use_simulated = (
            os.getenv("USE_SIMULATED_CLUSTER", "true").lower() == "true"
        )
        self._init_k8s_client()

    def _init_k8s_client(self):
        """Initialize Kubernetes client with in-cluster, kubeconfig, or simulated cluster"""
        # Check if simulated mode is forced
        if self.use_simulated:
            print("🎮 USE_SIMULATED_CLUSTER enabled - using simulated live data")
            self.simulated_cluster = SimulatedKubernetesCluster()
            return

        try:
            # Try in-cluster config first
            config.load_incluster_config()
            print("✅ Using in-cluster configuration")
        except config.ConfigException as e:
            print(f"⚠️  In-cluster config failed: {e}")
            try:
                # Fall back to kubeconfig
                config.load_kube_config()
                print("✅ Using local kubeconfig")
            except config.ConfigException as e2:
                print(f"❌ Could not load Kubernetes configuration: {e2}")
                print("🎮 Falling back to simulated cluster with live-like data")
                self.simulated_cluster = SimulatedKubernetesCluster()
                return

        self.api_client = client.ApiClient()
        self.metrics_api = client.CustomObjectsApi(self.api_client)
        print("✅ Kubernetes client initialized successfully")

    def get_namespace_usage(self) -> Optional[List[Dict[str, Any]]]:
        """Get CPU and memory usage per namespace from metrics API or simulated cluster.

        Quantities arrive as Kubernetes resource strings and are normalised
        here: CPU ends up in millicores (the n and u suffixes are scaled up,
        m is already millicores, a bare number is whole cores) and memory
        ends up in bytes (Ki, Mi, Gi, Ti and Pi are scaled up, a bare number
        is already bytes). Returns None when the metrics call fails or a
        quantity string cannot be parsed, so callers can show an empty state
        instead of crashing on one bad pod.
        """
        # Use simulated cluster if available
        if self.simulated_cluster:
            return self.simulated_cluster.get_namespace_usage()

        if not self.metrics_api:
            return None

        try:
            # Aggregate pod metrics by namespace
            namespace_usage = {}

            # Get pod metrics
            pod_metrics = self.metrics_api.list_cluster_custom_object(
                group="metrics.k8s.io", version="v1beta1", plural="pods"
            )

            for pod_item in pod_metrics.get("items", []):
                namespace = pod_item.get("metadata", {}).get("namespace", "default")

                if namespace not in namespace_usage:
                    namespace_usage[namespace] = {
                        "namespace": namespace,
                        "cpu_mcores": 0,
                        "memory_bytes": 0,
                    }

                for container in pod_item.get("containers", []):
                    usage = container.get("usage", {})

                    cpu_mcores = _parse_cpu_mcores(usage.get("cpu", "0"))

                    namespace_usage[namespace]["cpu_mcores"] += cpu_mcores

                    memory_bytes = _parse_memory_bytes(usage.get("memory", "0"))

                    namespace_usage[namespace]["memory_bytes"] += memory_bytes

            return list(namespace_usage.values())

        except (ApiException, ValueError) as e:
            print(f"Error fetching metrics: {e}")
            return None

    def get_pod_usage(self) -> Optional[List[Dict[str, Any]]]:
        """Get CPU and memory usage per pod from metrics API or simulated cluster.

        Uses the same quantity normalisation as get_namespace_usage: CPU in
        millicores, memory in bytes. Returns None on the same conditions, a
        failed metrics call or an unparsable quantity string.
        """
        # Use simulated cluster if available
        if self.simulated_cluster:
            return self.simulated_cluster.get_pod_usage()

        if not self.metrics_api:
            return None

        try:
            # Get pod metrics
            pod_metrics = self.metrics_api.list_cluster_custom_object(
                group="metrics.k8s.io", version="v1beta1", plural="pods"
            )

            pod_usage = []

            for pod_item in pod_metrics.get("items", []):
                namespace = pod_item.get("metadata", {}).get("namespace", "default")

                for container in pod_item.get("containers", []):
                    pod_name = pod_item.get("metadata", {}).get("name", "unknown")

                    usage = container.get("usage", {})

                    cpu_mcores = _parse_cpu_mcores(usage.get("cpu", "0"))

                    memory_bytes = _parse_memory_bytes(usage.get("memory", "0"))

                    pod_usage.append(
                        {
                            "namespace": namespace,
                            "pod": pod_name,
                            "cpu_mcores": cpu_mcores,
                            "memory_bytes": memory_bytes,
                        }
                    )

            return pod_usage

        except (ApiException, ValueError) as e:
            print(f"Error fetching pod metrics: {e}")
            return None
