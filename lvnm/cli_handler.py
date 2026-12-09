import argparse
import config

class CliHandler:
    def __init__(self):
        self.parser = argparse.ArgumentParser(
            description="",
            formatter_class=argparse.RawTextHelpFormatter
        )
        self._setup_args()

    def _setup_args(self):      
        # Version flag
        self.parser.add_argument(
            "-v", "--version", 
            action="version", 
            version=f"lvnm {config.VERSION}",
            help="Show the application version and exit."
        )

        # Headless running
        self.parser.add_argument(
            "-r", "--run",
            metavar="GAME",
            help=(
                "Launch a game in background mode.\n"
                "GAME is the name of a game added to the application or, together with --prefix,\n"
                "the path to an executable to run without adding it to the application.\n"
                "Examples:\n"
                "  /path/to/LVNM-x86_64.appimage -r Gamename\n"
                "  /path/to/LVNM-x86_64.appimage -p Prefix_Name -r /path/to/Game.exe"
            )
        )

        self.parser.add_argument(
            "-p", "--prefix",
            metavar="PREFIX",
            help=(
                "Wine/Proton prefix to run the executable given to --run in, like the \"Run in prefix\" button:\n"
                "global environment variables apply, but there is no time tracking or per-game settings.\n"
                "Use --list-prefixes to see the available names."
            )
        )

        self.parser.add_argument(
            "-l", "--list-prefixes",
            action="store_true",
            help="List the Wine/Proton prefixes with their type and runner, then exit."
        )

        # Only run the timetracker headless
        self.parser.add_argument(
            "-t", "--timetrack",
            metavar="gamename",
            help=(
                "Run the timetracker in the background over the name of the game selected.\n"
                "The application is launched from elsewhere like Steam.\n"
                "The game must exist in the application.\n"
                "Example:\n"
                "  /path/to/LVNM-x86_64.appimage --timetrack %%command%%"
            )
        )

        # Steam mode flag
        self.parser.add_argument(
            "--steam",
            action="store_true",
            help="Apply Steam-specific environment scrubbing (fixes Japanese paths and overlay issues)."
        )

    def parse(self):
        args = self.parser.parse_args()
        if args.prefix and not args.run:
            self.parser.error("-p/--prefix needs -r/--run with the path to the executable")
        return args