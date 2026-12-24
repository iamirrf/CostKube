"""Cost model that turns Kubernetes usage into hourly and monthly costs.

Rates come from a YAML config file and fall back to built in defaults
when the file is missing, unreadable, or not valid YAML, so pricing
keeps working on the default rates instead of failing at startup.
"""

from typing import Any, Dict, List

import yaml


class CostModel:
    """Prices CPU and memory usage from a small set of hourly rates.

    The rates live in cost_config under the keys currency,
    cpu_per_core_hour, and mem_per_gb_hour, loaded once at construction
    and then reused by every compute_cost call.
    """

    def __init__(self, config_path: str = "config/cost_model.yaml"):
        """Load the cost configuration from the YAML file at config_path.

        The merged configuration is stored on cost_config, with built in
        defaults filling any rate the file does not set.
        """
        self.config_path = config_path
        self.cost_config = self._load_cost_config()

    def _load_cost_config(self) -> Dict[str, Any]:
        """Load cost model configuration from the YAML file.

        Returns the built in defaults merged with whatever the file
        sets, so a file that names only one rate still gets the
        defaults for the rest. A missing, unreadable, or invalid file,
        and a file whose top level is not a mapping, all return the
        plain defaults.
        """
        defaults = {
            "currency": "USD",
            "cpu_per_core_hour": 0.031,
            "mem_per_gb_hour": 0.004,
        }
        try:
            with open(self.config_path, "r") as f:
                loaded = yaml.safe_load(f)
        except (OSError, yaml.YAMLError):
            # Default configuration if the file is missing, unreadable,
            # or not valid YAML. A broken config file should fall back to
            # the built in rates, not take pricing down at startup.
            return defaults

        if not isinstance(loaded, dict):
            return defaults

        return {**defaults, **loaded}

    def compute_cost(self, usage_data: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Compute cost for a list of usage data entries.

        Each entry is read for cpu_mcores (millicores, converted to
        cores) and memory_bytes (converted to GB); a missing or null
        value for either reads as zero. Every entry comes back as a
        copy of the original plus cpu_core_hours and memory_gb_hours
        for one hour, hourly_cost rounded to 4 places, and
        monthly_cost, the hourly cost over 730 hours rounded to 2
        places. The input entries themselves are not changed.
        """
        result = []

        for item in usage_data:
            # Calculate CPU core hours (convert millicores to cores)
            # A null usage value reads as zero, the same as a missing key:
            # one entry with a null field should not fail the whole run.
            cpu_cores = (item.get("cpu_mcores") or 0) / 1000.0
            cpu_core_hours = cpu_cores  # Assuming we're calculating per hour

            # Calculate memory GB hours (convert bytes to GB)
            memory_gb = (item.get("memory_bytes") or 0) / (1024**3)
            memory_gb_hours = memory_gb  # Assuming we're calculating per hour

            # Calculate costs
            cpu_cost = cpu_core_hours * self.cost_config["cpu_per_core_hour"]
            memory_cost = memory_gb_hours * self.cost_config["mem_per_gb_hour"]
            hourly_cost = cpu_cost + memory_cost
            monthly_cost = hourly_cost * 730  # 730 hours in a month

            # Create result entry with original data plus computed costs
            result_item = item.copy()
            result_item.update(
                {
                    "cpu_core_hours": cpu_core_hours,
                    "memory_gb_hours": memory_gb_hours,
                    "hourly_cost": round(hourly_cost, 4),
                    "monthly_cost": round(monthly_cost, 2),
                }
            )

            result.append(result_item)

        return result
