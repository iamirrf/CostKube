"""Demo data source for CostKube.

DemoData loads a small JSON snapshot of namespace and pod usage so the
UI and the cost views have something real to render before a cluster is
connected, or when a demo runs without one.
"""

import json
from typing import Any, Dict, List


class DemoData:
    """Namespace and pod usage loaded from one JSON demo file.

    The file is read once at construction and kept on demo_data. A
    missing file is not an error: the snapshot reads as empty namespace
    and pod lists, so a demo without its data file still starts and
    renders empty views instead of crashing. A file that exists but is
    not valid JSON still raises, because a corrupt snapshot should be
    visible rather than silently read as no usage.
    """

    def __init__(self, demo_data_path: str = "sample_data/demo_metrics.json"):
        self.demo_data_path = demo_data_path
        self.demo_data = self._load_demo_data()

    def _load_demo_data(self) -> Dict[str, Any]:
        """Load demo data from JSON file"""
        try:
            with open(self.demo_data_path, "r") as f:
                return json.load(f)
        except FileNotFoundError:
            # Return empty data if file not found
            return {"namespaces": [], "pods": []}

    def get_namespace_usage(self) -> List[Dict[str, Any]]:
        """Get demo namespace usage data"""
        return self.demo_data.get("namespaces", [])

    def get_pod_usage(self) -> List[Dict[str, Any]]:
        """Get demo pod usage data"""
        return self.demo_data.get("pods", [])
