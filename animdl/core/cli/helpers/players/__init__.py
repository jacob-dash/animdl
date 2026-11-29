from .android import AndroidIntentVIEW
from .ffplay import FFPlay
from .librewolf import LibreWolfPlayer
from .mpv import CelluloidPlayer, IINAPlayer, MPVDefaultPlayer
from .vlc import VLCPlayer

player_mapping = {
    "mpv": MPVDefaultPlayer,
    "iina": IINAPlayer,
    "vlc": VLCPlayer,
    "celluloid": CelluloidPlayer,
    "ffplay": FFPlay,
    "librewolf": LibreWolfPlayer,
    "android": AndroidIntentVIEW,
}
