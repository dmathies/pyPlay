from __future__ import annotations

from typing import Any

from ArtNet.helper import deserialize_device_info, serialize_device_info
from yaml import dump as yaml_dump
from yaml import safe_load


DEFAULT_ARTNET_CONFIG = {
    "net": 0,
    "sub": 0,
    "universe": 0,
    "port_name": "",
    "long_name": "",
}


def load_device_info(path: str = "device_config.json") -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as handle:
        return deserialize_device_info(handle.read())


def save_device_info(device_info: dict[str, Any], path: str = "device_config.json") -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(serialize_device_info(device_info))


def load_artnet_config(path: str = "artnet_config.yml") -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            config = safe_load(handle) or {}
    except FileNotFoundError:
        return dict(DEFAULT_ARTNET_CONFIG)
    return {**DEFAULT_ARTNET_CONFIG, **config}


def save_artnet_config(config: dict[str, Any], path: str = "artnet_config.yml") -> None:
    with open(path, "w", encoding="utf-8") as handle:
        yaml_dump(config, handle)
