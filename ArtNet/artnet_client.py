from pathlib import Path
from threading import Thread
from typing import Any
from artnet import OpCode
from ArtNet.client import  ArtNetClient
from dmx_storage import (
    load_artnet_config,
    load_device_info,
    save_artnet_config,
    save_device_info,
)


DEVICE_INFO = []
ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config.json"
DEVICE_INFO_PATH = ROOT_DIR / "device_config.json"

def poll_reply(op_code: OpCode, ip: str, port: int, reply: dict[str, Any]) -> None:
    print(f"Received {op_code.name} from {ip}:{port}")

def other_artnet(op_code: OpCode, ip: str, port: int, reply: dict[str, Any]) -> None:
    print(f"Received {op_code.name} from {ip}:{port}")

    for k, v in reply.items():
        print(f"\t{k} = {v}")

CONFIG:dict = {}

def main():

    global DEVICE_INFO, CONFIG

    client : ArtNetClient = ArtNetClient(ip="192.168.0.208")

    DEVICE_INFO = load_device_info(str(DEVICE_INFO_PATH))
    print(f"DEVICE_INFO configuration updated: {DEVICE_INFO_PATH}")

    CONFIG = load_artnet_config(str(CONFIG_PATH))

    client.set_config(CONFIG, DEVICE_INFO)
    client.register_rdm_config_callback(rdm_callback)
    client.register_config_callback(config_changed_callback)


    #artnet.subscribe(OpCode.ArtPollReply, poll_reply)
    #artnet.subscribe_other(other_artnet)

    x = Thread(target=client.artnet.listen, kwargs=dict(timeout=30.0))
    x.start()

    client.artnet.send_poll()

    x.join()

def rdm_callback(device_id:int, parameter_id: int):
    print(device_id, parameter_id)
    save_device_info(DEVICE_INFO, str(DEVICE_INFO_PATH))

def config_changed_callback():
    save_artnet_config(CONFIG, str(CONFIG_PATH))
    print("")

if __name__ == "__main__":
    main()
