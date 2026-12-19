"""Helpers that read and write the common linux-rt-upscaler options (profile, crop top) inside a parameter string."""
import re
import shlex
from pathlib import Path

def tokens(parameters):
    """Split a parameter string shell-style, falling back to whitespace when quotes are unbalanced."""
    try:
        return shlex.split(parameters)
    except ValueError:
        return parameters.split()

def parse_common(parameters):
    """Return the ``--profile`` and ``--crop-top`` values found in ``parameters``."""
    items = tokens(parameters)
    profile = ""
    crop_top = 0
    index = 0
    while index < len(items):
        token = items[index]
        if token in ("-p", "--profile") and index + 1 < len(items):
            profile = items[index + 1]
            index += 2
            continue
        if token.startswith("--profile="):
            profile = token.partition("=")[2]
        elif token == "--crop-top" and index + 1 < len(items):
            crop_top = _crop_value(items[index + 1])
            index += 2
            continue
        elif token.startswith("--crop-top="):
            crop_top = _crop_value(token.partition("=")[2])
        index += 1
    return profile, crop_top

def strip_common(parameters):
    """Return ``parameters`` without its profile and crop top options."""
    items = tokens(parameters)
    filtered = []
    index = 0
    while index < len(items):
        token = items[index]
        if token in ("-p", "--profile", "--crop-top"):
            index += 2
            continue
        if not (token.startswith("--profile=") or token.startswith("--crop-top=")):
            filtered.append(token)
        index += 1
    return shlex.join(filtered)

def build(extra, profile, crop_top):
    """Join the extra parameters with the chosen profile and crop top."""
    items = tokens(extra)
    if profile:
        items += ["--profile", profile]
    if crop_top:
        items += ["--crop-top", str(crop_top)]
    return shlex.join(items)

def with_common(parameters, profile=None, crop_top=None):
    """Rewrite ``parameters`` with a new profile and/or crop top, keeping every other option."""
    current_profile, current_crop = parse_common(parameters)
    return build(strip_common(parameters), current_profile if profile is None else profile, current_crop if crop_top is None else crop_top)

def config_path(parameters):
    """Return the upscaler config file given with --config, or the default location."""
    items = tokens(parameters)
    for index, token in enumerate(items):
        if token in ("-c", "--config") and index + 1 < len(items):
            return Path(items[index + 1]).expanduser()
        if token.startswith("--config="):
            return Path(token.partition("=")[2]).expanduser()
    return Path.home() / ".config" / "linux-rt-upscaler" / "config.yaml"

def load_profiles(parameters):
    """Read first-level keys below ``profiles:`` without requiring PyYAML."""
    try:
        lines = config_path(parameters).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []

    in_profiles = False
    profile_indent = None
    profiles = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if not in_profiles:
            if re.match(r"^profiles\s*:\s*(?:#.*)?$", stripped):
                in_profiles = True
            continue
        if indent == 0:
            break
        match = re.match(r"^([^:#][^:]*)\s*:\s*(?:#.*)?$", stripped)
        if not match:
            continue
        if profile_indent is None:
            profile_indent = indent
        if indent != profile_indent:
            continue
        name = match.group(1).strip().strip("'\"")
        if name and name not in profiles:
            profiles.append(name)
    return profiles

def _crop_value(text):
    """Parse a crop top value as a non-negative integer, or 0 if invalid."""
    try:
        return max(0, int(text))
    except ValueError:
        return 0
