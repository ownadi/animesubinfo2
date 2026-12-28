from animesubinfo2 import normalize


def test_removes_spaces():
    assert normalize("f o  o 2") == "foo2"


def test_removes_non_alphanumeric_characters():
    assert normalize("f-o!o&b'a_r.b£a)z") == "foobarbaz"


def test_lowercases():
    assert normalize("FOO") == "foo"


def test_strips_leading_zeros_of_number_tokens():
    assert normalize("02 03foo 01 bar01 11") == "23foo1bar0111"


def test_converts_roman_numerals():
    assert normalize("Season IV Episode II") == "season4episode2"
    assert normalize("Bakuman II") == normalize("Bakuman. 2") == "bakuman2"
    assert normalize("Part XIV") == "part14"


def test_leaves_words_that_only_look_roman():
    # "mix", "civil" and friends are words, not numbers.
    assert normalize("Mix Civil DMC") == "mixcivildmc"


def test_folds_diacritics():
    assert normalize("Pogromca demonów") == normalize("Pogromca demonow")
    assert normalize("Żółć") == "zolc"


def test_text_without_latin_characters_normalizes_to_nothing():
    assert normalize("恐怖コレクター") == ""
