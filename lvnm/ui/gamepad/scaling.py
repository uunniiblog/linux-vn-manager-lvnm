import re
import config
from settings_manager import SettingsManager

PX_PATTERN = re.compile(r"(\d+(?:\.\d+)?)px")

def zoom():
    """The UI zoom setting, between 0.5 and 3."""
    try:
        return min(3.0, max(0.5, float(SettingsManager().get(config.USER_CONF_UI_ZOOM, 1.0))))
    except (TypeError, ValueError):
        return 1.0

def px(value):
    """Scale a size in pixels by the UI zoom."""
    scaled = round(value * zoom())
    return max(1, scaled) if value > 0 else min(-1, scaled) if value < 0 else 0

def scale_style(style):
    """Scale every pixel size in a style sheet by the UI zoom."""
    return PX_PATTERN.sub(lambda match: f"{px(float(match.group(1)))}px", style)
