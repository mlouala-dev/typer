import pytest


pytest.importorskip("PyQt6")
pytest.importorskip("symspellpy")
pytest.importorskip("pyaudio")

from tools import translitteration as tr


def test_explode_arabic_handles_long_vowels():
    letters = tr.explode_arabic("qaal")
    assert letters[0] == ("q", "aa")
    assert letters[1] == ("l", "")


def test_get_arabic_numbers_converts_digits_and_marks_direction():
    assert tr.get_arabic_numbers("2019") == "\u0662\u0660\u0661\u0669"
    assert tr.get_arabic_numbers("12a", arabic=True) == "\u0661\u0662&#x200e;a"


def test_translitterate_outputs_expected_arabic_no_harakat():
    assert tr.translitterate("salaam", no_harakat=True) == "\u0633\u0644\u0627\u0645"


def test_translitterate_strips_harakat_from_existing_arabic():
    text = "\u0633\u064e\u0644\u064e\u0627\u0645"
    assert tr.translitterate(text, no_harakat=True) == "\u0633\u0644\u0627\u0645"
