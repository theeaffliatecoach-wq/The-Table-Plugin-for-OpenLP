# -*- coding: utf-8 -*-
"""Tests for The Table's Unicode-aware text normalization."""

import pytest

from contrib.plugins.thetable.lib.normalization import normalize_text


@pytest.mark.parametrize(
    ('source', 'expected'),
    [
        ('Crème Brûlée', 'creme brulee'),
        ('Straße', 'strasse'),
        ('  HELLO   WORLD  ', 'hello world'),
        ('Hello, World! 2026', 'hello world 2026'),
        ('ΕΛΛΆΔΑ', 'ελλαδα'),
        ('中文，测试', '中文 测试'),
        ('مُحَمَّد', 'محمد'),
        ('cafe\u0301', 'cafe'),
        ('foo_bar', 'foo bar'),
        ('hello—world', 'hello world'),
        ('hello🙂world', 'hello world'),
        ('!!! ___ —', ''),
        ('', ''),
        ('   \t\n  ', ''),
    ]
)
def test_normalize_text(source, expected):
    """Normalize Unicode, case, punctuation, symbols, and whitespace."""
    assert normalize_text(source) == expected


def test_normalize_none_returns_empty_string():
    """Nullable text values normalize to an empty string."""
    assert normalize_text(None) == ''


@pytest.mark.parametrize(
    'source',
    [
        42,
        3.14,
        True,
        ['hello'],
        {'text': 'hello'},
        b'hello',
    ]
)
def test_normalize_rejects_non_string_values(source):
    """Unsupported input types must not be silently converted."""
    with pytest.raises(TypeError):
        normalize_text(source)


@pytest.mark.parametrize(
    ('left', 'right'),
    [
        ('Crème', 'CREME'),
        ('Straße', 'STRASSE'),
        ('Hello, World!', 'hello world'),
        ('cafe\u0301', 'café'),
    ]
)
def test_equivalent_search_terms_normalize_identically(left, right):
    """Equivalent search terms must produce identical normalized text."""
    assert normalize_text(left) == normalize_text(right)


def test_normalization_is_idempotent():
    """Normalizing an already normalized value must not change it."""
    source = 'Crème—BRÛLÉE,  Straße!'
    normalized = normalize_text(source)

    assert normalize_text(normalized) == normalized
