from app.domain.serializers import short_description


def test_short_description():
    assert short_description(None) is None
    assert short_description("  \n") is None
    assert short_description(" Два\n слова ") == "Два слова"
    assert short_description("а" * 200) == "а" * 200
    assert short_description("а" * 201) == "а" * 199 + "…"
    assert short_description("а" * 199 + " конец") == "а" * 199 + "…"
    assert short_description("слово " * 34) == ("слово " * 33).rstrip() + "…"
