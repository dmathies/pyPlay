import json
import logging


LOGGER = logging.getLogger(__name__)


DEFAULT_CONFIG = {
    "dmx_config": {
        "net": 0,
        "sub": 0,
        "universe": 0,
        "port_name": "",
        "long_name": "",
    },
    "osc_config": {
        "osc_tx_port": 8000,
        "osc_rx_port": 9000,
        "osc_name": "Video1",
    },
    "ip_address": "auto",
}


class ConfigManager:
    def __init__(self, config_path="config.json"):
        self.config_path = config_path
        self.config = self.load_config()

    def load_config(self):
        try:
            with open(self.config_path, "r") as file:
                loaded = json.load(file)
                if not isinstance(loaded, dict):
                    return json.loads(json.dumps(DEFAULT_CONFIG))
                return _merge_defaults(loaded)
        except FileNotFoundError:
            return json.loads(json.dumps(DEFAULT_CONFIG))
        except (json.JSONDecodeError, OSError) as exc:
            LOGGER.warning(
                f"[Config] Failed to load {self.config_path}: {exc}. "
                "Using built-in defaults."
            )
            return json.loads(json.dumps(DEFAULT_CONFIG))

    def save_config(self):
        with open(self.config_path, "w", encoding="utf-8") as file:
            json.dump(self.config, file, indent=4)

    def get_ip_address(self):
        return self.config.get("ip_address", "auto")

    def get_osc_rx_port(self):
        return self.config.get("osc_config", {}).get("osc_rx_port", 9000)

    def get_osc_tx_port(self):
        return self.config.get("osc_config", {}).get("osc_tx_port", 8000)

    def get_osc_name(self):
        return self.config.get("osc_config", {}).get("osc_name", "None")


def _merge_defaults(loaded: dict) -> dict:
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    for key, value in loaded.items():
        if (
            isinstance(value, dict)
            and isinstance(merged.get(key), dict)
        ):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged
