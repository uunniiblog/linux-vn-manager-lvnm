"""Colors of the active desktop theme set by the cover grid shell whenever the theme changes."""
from ui.theme_manager import ThemeManager

# Default to the dark palette until the shell applies the active theme
colors = ThemeManager.PALETTES["dark"]
