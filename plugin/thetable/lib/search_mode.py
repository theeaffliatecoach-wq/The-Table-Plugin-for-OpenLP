"""Search modes owned by The Table, independent of OpenLP internals."""

from enum import IntEnum


class TheTableSearchMode(IntEnum):
    """Supported search scopes for The Table."""

    Titles = 1
    Themes = 2
    Slides = 3
