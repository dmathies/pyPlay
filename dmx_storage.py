from __future__ import annotations

import json
from typing import Any

from ArtNet.helper import deserialize_device_info, serialize_device_info
from yaml import safe_load


DEFAULT_ARTNET_CONFIG = {
    "net": 0,
    "sub": 0,
    "universe": 0,
    "port_name": "",
    "long_name": "",
}


def _load_json_config(path: str) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError):
        return {}

    return data if isinstance(data, dict) else {}


def load_device_info(path: str = "device_config.json") -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as handle:
        return deserialize_device_info(handle.read())


def save_device_info(device_info: dict[str, Any], path: str = "device_config.json") -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(serialize_device_info(device_info))


def load_artnet_config(
    path: str = "config.json",
    legacy_path: str = "artnet_config.yml",
) -> dict[str, Any]:
    json_config = _load_json_config(path)
    dmx_config = json_config.get("dmx_config")
    if isinstance(dmx_config, dict):
        return {**DEFAULT_ARTNET_CONFIG, **dmx_config}

    try:
        with open(legacy_path, "r", encoding="utf-8") as handle:
            config = safe_load(handle) or {}
    except FileNotFoundError:
        return dict(DEFAULT_ARTNET_CONFIG)
    merged = {**DEFAULT_ARTNET_CONFIG, **config}
    save_artnet_config(merged, path)
    return merged


def save_artnet_config(config: dict[str, Any], path: str = "config.json") -> None:
    json_config = _load_json_config(path)
    json_config["dmx_config"] = {**DEFAULT_ARTNET_CONFIG, **config}

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(json_config, handle, indent=2)
