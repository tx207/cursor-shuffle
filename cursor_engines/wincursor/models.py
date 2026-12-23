"""Data passed between the platform-independent cursor conversion stages."""
from dataclasses import dataclass, field
from typing import Literal


class CursorFormatError(ValueError):
    """The input is malformed or exceeds the decoder's resource limits."""


class UnsafeArchiveError(ValueError):
    """An archive cannot safely be extracted."""


class ThemeImportError(RuntimeError):
    """A theme could not be imported."""


@dataclass
class CursorBitmap:
    rgba: bytes
    width: int
    height: int
    xhot: int
    yhot: int
    nominal: int


@dataclass
class AnimFrame:
    images: list[CursorBitmap] = field(default_factory=list)
    delay_ms: int = 0


@dataclass
class DecodedCursor:
    frames: list[AnimFrame]
    source_name: str = ""


@dataclass
class ConvertOptions:
    shadow: bool = False
    shadow_color: tuple[int, int, int, int] = (0, 0, 0, 128)
    shadow_blur_ratio: float = 0.06
    shadow_offset_ratio: tuple[float, float] = (0.05, 0.05)
    scale: float = 1.0
    default_jiffy_rate: int = 4
    min_delay_ms: int = 16
    inherit_theme: str = "Adwaita"
    xor_policy: Literal["invert_opaque", "black", "transparent"] = "invert_opaque"
