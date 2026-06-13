import json


class ConfigManager:
    def __init__(self, config_path="config.json"):
        self.config_path = config_path
        self.config = self.load_config()

    def load_config(self):
        try:
            with open(self.config_path, "r") as file:
                return json.load(file)
        except FileNotFoundError:
            return {
                "osc_config": {
                    "osc_tx_port": 8000,
                    "osc_rx_port": 9000,
                    "osc_name": "Video1",
                },
                "ip_address": "auto",
            }
        except (json.JSONDecodeError, OSError) as exc:
            print(
                f"[Config] Failed to load {self.config_path}: {exc}. "
                "Using built-in defaults."
            )
            return {
                "osc_config": {
                    "osc_tx_port": 8000,
                    "osc_rx_port": 9000,
                    "osc_name": "Video1",
                },
                "ip_address": "auto",
            }

    def save_config(self):
        with open(self.config_path, "w") as file:
            json.dump(self.config, file, indent=4)

    def get_ip_address(self):
        return self.config.get("ip_address", "auto")

    def get_osc_rx_port(self):
        return self.config.get("osc_config", {}).get("osc_rx_port", 9000)

    def get_osc_tx_port(self):
        return self.config.get("osc_config", {}).get("osc_tx_port", 8000)

    def get_osc_name(self):
        return self.config.get("osc_config", {}).get("osc_name", "None")
