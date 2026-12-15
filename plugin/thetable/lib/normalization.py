# -*- coding: utf-8 -*-
"""Unicode-aware text normalization for The Table."""

import re
import unicodedata


_WHITESPACE_PATTERN = re.compile(r'\s+')


def normalize_text(value):
    """
    Normalize text for consistent searching and indexing.

    The normalization process:
    1. Treat None as empty text.
    2. Reject unsupported input types.
    3. Apply Unicode NFKD decomposition and case folding.
    4. Remove Unicode combining marks.
    5. Replace punctuation, symbols, and other separators with spaces.
    6. Collapse whitespace and trim the result.

    Unicode letters and numbers are preserved across writing systems.

    :param str | None value: The source text.
    :return: Normalized text.
    :rtype: str
    :raises TypeError: If value is neither str nor None.
    """
    if value is None:
        return ''

    if not isinstance(value, str):
        raise TypeError(
            'normalize_text() expects a string or None, '
            f'not {type(value).__name__}'
        )

    decomposed = unicodedata.normalize('NFKD', value).casefold()
    decomposed = unicodedata.normalize('NFKD', decomposed)

    normalized_characters = []

    for character in decomposed:
        category = unicodedata.category(character)

        if category.startswith('M'):
            continue

        if category.startswith(('L', 'N')):
            normalized_characters.append(character)
        elif character.isspace():
            normalized_characters.append(' ')
        else:
            normalized_characters.append(' ')

    normalized = ''.join(normalized_characters)

    return _WHITESPACE_PATTERN.sub(' ', normalized).strip()
