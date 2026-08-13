import json
import logging
import re
from dataclasses import dataclass, fields
from typing import List, Optional, Dict, Any, Union
from datetime import datetime, timedelta
from enum import Enum

try:
    from enum import StrEnum
except ImportError:
    # Python 3.10 compatibility
    class StrEnum(str, Enum):
        pass


LOGGER = logging.getLogger(__name__)


# === Enums ===
class CueType(StrEnum):
    GroupCue = "GroupCue"
    DummyCue = "DummyCue"
    SoundCue = "SoundCue"
    TimeCodeCue = "TimeCodeCue"
    StopCue = "StopCue"
    VolumeCue = "VolumeCue"
    VideoCue = "VideoCue"
    PyVideoCue = "PyVideoCue"
    VideoFramingCue = "VideoFramingCue"
    ShaderParamsCue = "ShaderParamsCue"
    DowserCue = "DowserCue"


class AlphaMode(StrEnum):
    Opaque = "Opaque"  # Layer alpha comes from alpha uniform
    Video = "Video"  # Layer alpha comes from Video.a
    Alpha = "Alpha"  # Layer alpha comes from Video2.r
    GradientWipe = (
        "GradientWipe"  # Layer alpha comes from Video2.r applied as a gradient wipe
    )
    # Mix = "Mix"  # Alpha uniform blends between Video1.rgb and Video2.rgb

    def to_number(self):
        if self == AlphaMode.Opaque:
            return 0
        elif self == AlphaMode.Video:
            return 1
        elif self == AlphaMode.Alpha:
            return 2
        elif self == AlphaMode.GradientWipe:
            return 3


class LoopMode(StrEnum):
    OneShot = "OneShot"
    Looped = "Looped"
    LoopedInfinite = "LoopedInfinite"
    HoldLastFrame = "HoldLastFrame"


class StopMode(StrEnum):
    Immediate = "Immediate"
    LoopEnd = "LoopEnd"


class FadeType(StrEnum):
    Linear = "Linear"
    SCurve = "SCurve"
    Square = "Square"
    InverseSquare = "InverseSquare"


# === Timecode Utilities ===
def parse_timecode(time_str: str) -> timedelta:
    h, m, sec_part = time_str.split(":")

    if "." in sec_part:
        sec_str, frac_str = sec_part.split(".", 1)
    else:
        sec_str, frac_str = sec_part, ""

    # Support arbitrary fractional second precision from cue editors.
    # Timedelta stores up to microseconds, so trim or pad accordingly.
    frac_digits = "".join(ch for ch in frac_str if ch.isdigit())
    if frac_digits:
        frac_digits = frac_digits[:6].ljust(6, "0")
        microseconds = int(frac_digits)
    else:
        microseconds = 0

    return timedelta(
        hours=int(h),
        minutes=int(m),
        seconds=int(sec_str),
        microseconds=microseconds,
    )


def format_timecode(td: timedelta) -> str:
    total_seconds = int(td.total_seconds())
    hundredths = (td.microseconds // 10000) % 100
    h, rem = divmod(total_seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02}.{hundredths:02}"


def parse_enum(enum_class, value, default=None):
    try:
        return enum_class(value)
    except (TypeError, ValueError):
        try:
            return default or list(enum_class)[value]
        except (IndexError, TypeError):
            return default

# === Point, and FramingShutter ===
@dataclass
class Point:
    x: float
    y: float


@dataclass
class ShaderParam:
    name: str
    value: float


@dataclass
class FramingShutter:
    rotation: float
    maskStart: float
    softness: float


@dataclass
class Cue:
    type: CueType
    qid: str
    parent: Optional[str]
    name: str
    description: str
    halt: bool
    enabled: bool
    delay: timedelta
    loopMode: LoopMode
    loopCount: int


@dataclass
class GroupCue(Cue):
    pass


@dataclass
class DummyCue(Cue):
    pass


@dataclass
class SoundCue(Cue):
    path: str
    startTime: timedelta
    duration: timedelta
    volume: float
    fadeIn: float
    fadeOut: float
    fadeType: FadeType


@dataclass
class TimeCodeCue(Cue):
    startTime: timedelta
    duration: timedelta


@dataclass
class StopCue(Cue):
    stopQids: list[str]
    stopMode: StopMode
    fadeOutTime: float
    fadeType: FadeType

    @property
    def stopQid(self) -> Optional[str]:
        return self.stopQids[0] if self.stopQids else None


@dataclass
class VolumeCue(Cue):
    soundQid: str
    fadeTime: float
    volume: float
    fadeType: FadeType


@dataclass
class VideoFraming(Cue):
    fadeIn: float = 0
    fadeType: FadeType = FadeType.Linear
    corners: Optional[List[Point]] = None
    framing: Optional[List[FramingShutter]] = None


@dataclass
class VideoCue(Cue):
    path: str
    shader: str = "default"
    zIndex: int = 0
    alphaPath: Optional[str] = None
    dmxAddress: Optional[int] = None  # Start channel for RGB + optional layerAlpha on channel 4
    stompsOthers: bool = False
    alphaMode: Optional[AlphaMode] = AlphaMode.Opaque
    alphaSoftness: Optional[float] = 0.0
    startTime: Optional[timedelta] = None
    duration: Optional[timedelta] = None
    playbackDuration: Optional[timedelta] = None
    dimmer: Optional[float] = None
    volume: Optional[float] = None
    fadeIn: Optional[float] = None
    fadeOut: Optional[float] = None
    fadeType: Optional[FadeType] = None
    brightness: Optional[float] = None
    contrast: Optional[float] = None
    gamma: Optional[float] = None
    scale: Optional[float] = 1.0
    rotation: Optional[float] = 0.0
    offset: Optional[Point] = None
    shaderParameters: Optional[list[ShaderParam]] = None


@dataclass
class ShaderParams(Cue):
    videoQid: str
    fadeIn: float = 0
    fadeType: FadeType = FadeType.Linear
    shaderParameters: Optional[list[ShaderParam]] = None


@dataclass
class DowserCue(Cue):
    # 0..100 maps to a physical 0..180 degree command.
    # Negative values are treated as a home command.
    angle: Optional[float] = None
    home: bool = False
    port: Optional[str] = None


CueUnion = Union[
    GroupCue,
    DummyCue,
    SoundCue,
    TimeCodeCue,
    StopCue,
    VolumeCue,
    VideoCue,
    VideoFraming,
    ShaderParams,
    DowserCue,
]


VideoCueUnion = Union[
    VideoCue,
    VideoFraming,
    ShaderParams,
]


@dataclass
class ShowMetadata:
    title: str = "Untitled"
    description: str = ""
    author: str = ""
    date: str = datetime.today().isoformat()
    audioLatency: int = 100
    audioOutputDriver: int = 0
    audioOutputDevice: str = ""
    oscNIC: str = ""
    oscRXPort: int = 9000
    oscTXPort: int = 8000
    enableRemoteControl: bool = True
    isRemoteHost: bool = False
    syncShowFileOnSave: bool = False
    nodeName: str = "Video1"
    remoteNodes: tuple[dict[str, str]] = tuple()
    mscRXPort: int = 6004
    mscTXPort: int = 6004
    mscRXDevice: int = 112
    mscTXDevice: int = 113
    mscExecutor: int = -1
    mscPage: int = -1

@dataclass
class QProjConfig:
    fileFormatVersion: int
    showSettings: ShowMetadata
    columnWidths: List[float]
    cues: List[CueUnion]


def parse_point(p: dict[str, float]) -> Point:
    return Point(p.get("X", 0), p.get("Y", 0))


def parse_offset(data: Dict[str, Any]) -> Point:
    if "xPos" in data or "yPos" in data:
        return Point(float(data.get("xPos", 0.0)), float(data.get("yPos", 0.0)))
    if "offset" in data:
        return parse_point(data["offset"])
    return Point(0, 0)


def parse_framing(f: Dict[str, Any]) -> FramingShutter:
    return FramingShutter(
        rotation=f.get("rotation", 0.0),
        maskStart=f.get("maskStart", 0.0),
        softness=f.get("softness", 0.0),
    )


def parse_shader_param(p: dict[str, float]) -> ShaderParam:
    return ShaderParam(p.get("name", ""), p.get("value", 0))


def parse_optional_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)

    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y"):
        return True
    if text in ("0", "false", "no", "off", "n"):
        return False
    return default


DMX_ADDRESS_PATTERN = re.compile(r"^\s*(\d+)\s*-\s*(\d+)\s*$")
DMX_CHANNEL_PATTERN = re.compile(r"^\s*(\d+)\s*$")


def parse_dmx_address(value: Any, cue_id: str = "") -> Optional[int]:
    """
    Parse a DMX start channel.
    Preferred format is a simple integer/string channel number.
    Legacy "Universe-Channel" input is also accepted; the universe part is ignored
    because the active universe now comes from artnet_config / runtime DMX updates.
    RGB channels are assumed, so base channel must be 1..510.
    """
    if value is None:
        return None

    text = str(value).strip()
    if text == "":
        return None

    # Treat the common "unpatched" sentinel as no DMX mapping.
    if text in ("0", "0-0"):
        return None

    channel_match = DMX_CHANNEL_PATTERN.match(text)
    if channel_match:
        channel = int(channel_match.group(1))
        if channel < 1 or channel > 510:
            LOGGER.warning(
                f"[qplayer_config] Invalid dmxAddress '{value}'"
                f"{' for cue ' + cue_id if cue_id else ''}. Channel must be 1..510 for RGB (+ optional A on channel 4)."
            )
            return None
        return channel

    match = DMX_ADDRESS_PATTERN.match(text)
    if not match:
        LOGGER.warning(
            f"[qplayer_config] Invalid dmxAddress '{value}'"
            f"{' for cue ' + cue_id if cue_id else ''}. Expected a channel number or legacy 'Universe-Channel'."
        )
        return None

    channel = int(match.group(2))

    if channel < 1 or channel > 510:
        LOGGER.warning(
            f"[qplayer_config] Invalid dmxAddress '{value}'"
            f"{' for cue ' + cue_id if cue_id else ''}. Channel must be 1..510 for RGB (+ optional A on channel 4)."
        )
        return None

    return channel


def parse_cue(data: Dict[str, Any]) -> CueUnion:
    cue_type_raw = data["$type"]
    if cue_type_raw == "VideoDowserCue":
        cue_type_raw = CueType.DowserCue.value

    base = {
        "type": parse_enum(CueType, cue_type_raw),
        "qid": str(data["qid"]),
        "parent": data.get("parent"),
        "name": data.get("name", ""),
        "description": data.get("description", ""),
        "halt": data.get("halt", True),
        "enabled": data.get("enabled", True),
        "delay": parse_timecode(data.get("delay", "00:00:00.00")),
        "loopMode": parse_enum(LoopMode, data.get("loopMode")),
        "loopCount": data.get("loopCount", 0),
    }

    cue_type = base["type"]
    if cue_type == CueType.SoundCue:
        return SoundCue(
            **base,
            path=data.get("path", ""),
            startTime=parse_timecode(data.get("startTime", "00:00:00.00")),
            duration=parse_timecode(data.get("duration", "00:00:00.00")),
            volume=data.get("volume", 1.0),
            fadeIn=data.get("fadeIn", 0.0),
            fadeOut=data.get("fadeOut", 0.0),
            fadeType=parse_enum(FadeType, data.get("fadeType")),
        )
    elif cue_type == CueType.TimeCodeCue:
        return TimeCodeCue(
            **base,
            startTime=parse_timecode(data.get("startTime", "00:00:00.00")),
            duration=parse_timecode(data.get("duration", "00:00:00.00")),
        )
    elif cue_type == CueType.StopCue:
        stop_qids = data.get("stopQids")
        if stop_qids is None:
            legacy_stop_qid = data.get("stopQid")
            stop_qids = [] if legacy_stop_qid is None else [legacy_stop_qid]
        return StopCue(
            **base,
            stopQids=[str(qid) for qid in stop_qids],
            stopMode=parse_enum(StopMode, data.get("stopMode")),
            fadeOutTime=data.get("fadeOutTime", 0.0),
            fadeType=parse_enum(FadeType, data.get("fadeType")),
        )
    elif cue_type == CueType.VolumeCue:
        return VolumeCue(
            **base,
            soundQid=str(data.get("soundQid")),
            fadeTime=data.get("fadeTime", 0.0),
            volume=data.get("volume", 1.0),
            fadeType=parse_enum(FadeType, data.get("fadeType")),
        )
    elif cue_type in (CueType.VideoCue, CueType.PyVideoCue):
        playback_duration = None
        if "playbackDuration" in data and data.get("playbackDuration") not in (None, ""):
            playback_duration = parse_timecode(data.get("playbackDuration", "00:00:00.00"))

        return VideoCue(
            **base,
            path=data.get("path", ""),
            zIndex=data.get("zIndex", 0),
            shader=data.get("shader", "default"),
            alphaPath=data.get("alphaPath", ""),
            dmxAddress=parse_dmx_address(data.get("dmxAddress"), str(base["qid"])),
            alphaMode=parse_enum(AlphaMode, data.get("alphaMode")),
            alphaSoftness=data.get("alphaSoftness", 0.0),
            startTime=parse_timecode(data.get("startTime", "00:00:00.00")),
            duration=parse_timecode(data.get("duration", "00:00:00.00")),
            playbackDuration=playback_duration,
            dimmer=data.get("dimmer", 1.0),
            volume=data.get("volume", 1.0),
            fadeIn=data.get("fadeIn", 0.0),
            fadeOut=data.get("fadeOut", 0.0),
            fadeType=parse_enum(FadeType, data.get("fadeType")),
            brightness=data.get("brightness", 1.0),
            contrast=data.get("contrast", 1.0),
            gamma=data.get("gamma", 1.0),
            scale=data.get("scale", 1.0),
            rotation=data.get("rotation", 0.0),
            stompsOthers=data.get("stompsOthers", False),
            offset=parse_offset(data),
            shaderParameters=[
                parse_shader_param(x)
                for x in data.get("shaderParameters", data.get("uniforms", []))
            ],
        )
    elif cue_type == CueType.VideoFramingCue:
        return VideoFraming(
            **base,
            fadeIn=data.get("fadeTime", 0.0),
            fadeType=parse_enum(FadeType, data.get("fadeType")),
            corners=[
                parse_point(p)
                for p in data.get("corners", [[0, 0], [1, 0], [0, 1], [1, 1]])
            ],
            framing=[parse_framing(f) for f in data.get("framing", [{}, {}, {}, {}])],
        )
    elif cue_type == CueType.ShaderParamsCue:
        target_qid = data.get("targetQid")
        target = data.get("target", "0")
        return ShaderParams(
            **base,
            videoQid=str(target_qid if target_qid not in (None, "") else target),
            fadeIn=data.get("fadeTime", 0.0),
            fadeType=parse_enum(FadeType, data.get("fadeType")),
            shaderParameters=[
                parse_shader_param(x)
                for x in data.get("shaderParameters", data.get("uniforms", []))
            ],
        )
    elif cue_type == CueType.DowserCue:
        angle = parse_optional_float(data.get("angle", data.get("position")))
        home = parse_bool(data.get("home"), False)
        if angle is not None and angle < 0:
            home = True

        return DowserCue(
            **base,
            angle=angle,
            home=home,
            port=data.get("port"),
        )
    elif cue_type == CueType.GroupCue:
        return GroupCue(**base)
    elif cue_type == CueType.DummyCue:
        return DummyCue(**base)
    return DummyCue(**base)


def parse_qproj_data(data: dict[str, Any]) -> QProjConfig:
    cues = [parse_cue(c) for c in data["cues"]]
    valid_show_metadata_fields = {field.name for field in fields(ShowMetadata)}
    show_metadata = ShowMetadata(
        **{
            key: value
            for key, value in data.get("showSettings", {}).items()
            if key in valid_show_metadata_fields
        }
    )
    return QProjConfig(
        fileFormatVersion=data["fileFormatVersion"],
        showSettings=show_metadata,
        columnWidths=data.get("columnWidths", []),
        cues=cues,
    )


def load_qproj_from_bytes(payload: bytes) -> QProjConfig:
    return parse_qproj_data(json.loads(payload.decode("utf-8")))


def load_qproj(path: str) -> QProjConfig:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return parse_qproj_data(data)
