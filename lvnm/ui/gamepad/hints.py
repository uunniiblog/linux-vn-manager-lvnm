from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

CONTEXT = "GamepadHints"
SEPARATOR = "     "

def hint(text, *args):
    """Translate a hint and fill in its {0}, {1} placeholders."""
    translated = QCoreApplication.translate(CONTEXT, text)
    return translated.format(*args) if args else translated

def join(*parts):
    """Translate hint parts and join them with the usual spacing."""
    return SEPARATOR.join(hint(part) for part in parts)

# Shell: main menu bar focused, or a page without hints of its own
SHELL_MENU = QT_TRANSLATE_NOOP("GamepadHints", "←/→  Choose     A  Open     ↑/B  Back     LB/RB  Section")
SHELL_DEFAULT = QT_TRANSLATE_NOOP("GamepadHints", "LB/RB  Section")

# Library carousel: the Add game tile or a game selected
LIBRARY_ADD_TILE = QT_TRANSLATE_NOOP("GamepadHints", "A  Add game     ☰  Library menu     Y  Sort     B  Menu     ↑/↓  Category     LB/RB  Section")
LIBRARY_GAME = QT_TRANSLATE_NOOP("GamepadHints", "A  Details     X  Play     Y  Sort     ☰  Library menu     B  Menu     ↑/↓  Category     L2/R2  Page     LB/RB  Section")

# Settings panels (base of most two-pane screens): rows, categories, choice list and text entry pages
PANEL_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     B/←  Categories     L2/R2  Category     LB/RB  Section")
PANEL_CATEGORIES = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     B  Back     L2/R2  Category     LB/RB  Section")
CHOICE_LIST = QT_TRANSLATE_NOOP("GamepadHints", "A  Choose     B  Cancel")
TEXT_ENTRY = QT_TRANSLATE_NOOP("GamepadHints", "A/Enter  {0}     B/Esc  Cancel")
TEXT_ENTRY_WITH_ALTERNATIVE = QT_TRANSLATE_NOOP("GamepadHints", "A/Enter  {0}     X/Ctrl+Enter  {1}     B/Esc  Cancel")
# Text entry with the on-screen keyboard: letters and symbols, or the number pad of numeric fields
KEYBOARD_TYPING = QT_TRANSLATE_NOOP("GamepadHints", "A  Type     X  Delete     Y  Space     LB/RB  Cursor     L2  Shift     R2  Symbols")
KEYBOARD_NUMBERS = QT_TRANSLATE_NOOP("GamepadHints", "A  Type     X  Delete     LB/RB  Cursor")
KEYBOARD_CONFIRM = QT_TRANSLATE_NOOP("GamepadHints", "☰  {0}")
KEYBOARD_ALTERNATIVE = QT_TRANSLATE_NOOP("GamepadHints", "⧉  {0}")
KEYBOARD_CANCEL = QT_TRANSLATE_NOOP("GamepadHints", "B  Cancel")

# Metadata search (game detail, add game, import game): while a search runs
METADATA_SEARCHING = QT_TRANSLATE_NOOP("GamepadHints", "Searching…     B/Esc  Cancel")

# Game detail: rows and categories
GAME_DETAIL_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     B/←  Categories     X  Play     L2/R2  Category     LB/RB  Section")
GAME_DETAIL_CATEGORIES = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     B  Library     X  Play     L2/R2  Category     LB/RB  Section")

# Image picker (game detail Images): search results or the image grid
IMAGE_PICKER_RESULTS = QT_TRANSLATE_NOOP("GamepadHints", "A  Open     Y  Change search     B  Cancel     X  Play")
IMAGE_PICKER_IMAGES = QT_TRANSLATE_NOOP("GamepadHints", "A  Use image     B  Back to results     X  Play")

# Add game and import game forms
ADD_GAME_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     X  Save     B  Cancel")
IMPORT_GAME_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     X  Import     B  Cancel")

# Prefixes: list, form rows of an existing, new or unsaved prefix, and the create-only form opened from a game
PREFIXES_CATEGORIES = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     Y  Sort     L2/R2  Prefix     B  Menu     LB/RB  Section")
PREFIXES_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     B/←  Prefixes     L2/R2  Prefix     LB/RB  Section")
PREFIXES_ROWS_UNSAVED = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     X  Save     B/←  Prefixes     L2/R2  Prefix     LB/RB  Section")
PREFIXES_ROWS_NEW = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     X  Create     B/←  Prefixes     L2/R2  Prefix     LB/RB  Section")
PREFIXES_CREATE_ONLY = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     X  Create     B  Back to game")

# Runners: download row, an installed runner, its actions, and the release download page
RUNNERS_DOWNLOAD_ROW = QT_TRANSLATE_NOOP("GamepadHints", "A  Download     Y  Sort     L2/R2  Wine/Proton     B  Menu     LB/RB  Section")
RUNNERS_INSTALLED = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Options     X  Delete     Y  Sort     L2/R2  Wine/Proton     B  Menu     LB/RB  Section")
RUNNERS_DETAIL = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     B/←  Runners     LB/RB  Section")
RUNNERS_RELEASES = QT_TRANSLATE_NOOP("GamepadHints", "↑/↓  Version     A  Download     L2/R2  Page     B  Back")
RUNNERS_RELEASES_WITH_BUILDS = QT_TRANSLATE_NOOP("GamepadHints", "↑/↓  Version     ←/→  Build     A  Download     L2/R2  Page     B  Back")
RUNNERS_PAGER_NEWER = QT_TRANSLATE_NOOP("GamepadHints", "L2  ← Newer")
RUNNERS_PAGER_OLDER = QT_TRANSLATE_NOOP("GamepadHints", "Older →  R2")

# Statistics: game and timeframe views, and the log entries editor
STATISTICS_GAMES = QT_TRANSLATE_NOOP("GamepadHints", "←/→  Game     A  All games     L2/R2  Tab     B  Menu     LB/RB  Section")
STATISTICS_TIMEFRAMES = QT_TRANSLATE_NOOP("GamepadHints", "←/→  Timeframe     A  All timeframes     L2/R2  Tab     B  Menu     LB/RB  Section")
LOG_ENTRIES_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Edit     B/←  Days     L2/R2  Tab     LB/RB  Section")
LOG_ENTRIES_DAYS = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     ↑/↓  Day     B  Menu     L2/R2  Tab     LB/RB  Section")

# Settings page: category list
SETTINGS_CATEGORIES = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     B  Menu     L2/R2  Category     LB/RB  Section")

# Save data locations of a game: rows and the location list
SAVEDATA_CONFIG_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     B/←  List     ☰  Save     L2/R2  Next in list")
SAVEDATA_CONFIG_LIST = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     ☰  Save     B  Back")

# Save data manager in settings: rows and the game list
SAVEDATA_MANAGER_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Select     B/←  Games     Y  Filter     L2/R2  Game")
SAVEDATA_MANAGER_LIST = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     Y  Filter     B  Back")

# Environment variables manager: fields, the variable list, and moving a variable
ENV_VARS_ROWS = QT_TRANSLATE_NOOP("GamepadHints", "A  Edit     B/←  Variables     Y  Filter     ☰  Add     L2/R2  Variable")
ENV_VARS_LIST = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     X  Move     Y  Filter     ☰  Add variable     B  Back")
ENV_VARS_MOVING = QT_TRANSLATE_NOOP("GamepadHints", "↑/↓  Move     A/X  Drop here     B  Cancel")
ENV_VARS_MOVING_ROW = QT_TRANSLATE_NOOP("GamepadHints", "Moving  ·  ↑/↓ place it, A drop, B cancel")

# Message box: several buttons or a single one
MESSAGE_BOX_CHOICE = QT_TRANSLATE_NOOP("GamepadHints", "←/→  Choose     A  {0}     B  Cancel")
MESSAGE_BOX_SINGLE = QT_TRANSLATE_NOOP("GamepadHints", "A/B  {0}")

# Log viewer: parts joined depending on the log state, and the paused status
LOG_SCROLL = QT_TRANSLATE_NOOP("GamepadHints", "↑/↓  Scroll")
LOG_PAGE = QT_TRANSLATE_NOOP("GamepadHints", "L2/R2  Page")
LOG_OLDEST_NEWEST = QT_TRANSLATE_NOOP("GamepadHints", "LB/RB  Oldest/Newest")
LOG_SIDEWAYS = QT_TRANSLATE_NOOP("GamepadHints", "←/→  Sideways")
LOG_WRAP = QT_TRANSLATE_NOOP("GamepadHints", "Y  Wrap lines")
LOG_UNWRAP = QT_TRANSLATE_NOOP("GamepadHints", "Y  Unwrap lines")
LOG_SAVE = QT_TRANSLATE_NOOP("GamepadHints", "X  Save to file")
LOG_CLOSE = QT_TRANSLATE_NOOP("GamepadHints", "B  Close")
LOG_PAUSED = QT_TRANSLATE_NOOP("GamepadHints", "Paused · RB jumps to the newest line")

# File browser: typing a name or path, the places pane, and parts joined for the file list
FILE_BROWSER_TYPING_NAME = QT_TRANSLATE_NOOP("GamepadHints", "A/Enter  Save     B/Esc  Stop typing")
FILE_BROWSER_TYPING_PATH = QT_TRANSLATE_NOOP("GamepadHints", "A/Enter  Go     B/Esc  Stop typing")
FILE_BROWSER_KEYBOARD_STOP = QT_TRANSLATE_NOOP("GamepadHints", "B  Stop typing")
FILE_BROWSER_PLACES = QT_TRANSLATE_NOOP("GamepadHints", "A/→  Open     B  Cancel     X  Type a path     Y  Hidden files")
FILE_BROWSER_ACCEPT = QT_TRANSLATE_NOOP("GamepadHints", "A  {0}")
FILE_BROWSER_CANCEL = QT_TRANSLATE_NOOP("GamepadHints", "B  Cancel")
FILE_BROWSER_PARENT = QT_TRANSLATE_NOOP("GamepadHints", "B  Parent folder")
FILE_BROWSER_TO_PLACES = QT_TRANSLATE_NOOP("GamepadHints", "←  Places")
FILE_BROWSER_TYPE_PATH = QT_TRANSLATE_NOOP("GamepadHints", "X  Type a path")
FILE_BROWSER_HIDDEN = QT_TRANSLATE_NOOP("GamepadHints", "Y  Hidden files")
FILE_BROWSER_SORT = QT_TRANSLATE_NOOP("GamepadHints", "⧉  Sort")
FILE_BROWSER_FILE_TYPE = QT_TRANSLATE_NOOP("GamepadHints", "LB/RB  File type")
FILE_BROWSER_NAME_AND_SAVE = QT_TRANSLATE_NOOP("GamepadHints", "☰  Name and save")
FILE_BROWSER_CONFIRM = QT_TRANSLATE_NOOP("GamepadHints", "☰  {0}")
