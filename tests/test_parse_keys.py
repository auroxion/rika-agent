from src.utils.parse_keys import parse_keys


def test_parse_simple():
    text = 'openrouter:"sk-abc1234567890" groq:gsk_4567890123 google=AIzaXYZ1234567'
    keys = parse_keys(text)
    assert keys["openrouter"] == "sk-abc1234567890"
    assert keys["groq"] == "gsk_4567890123"
    assert keys["google"] == "AIzaXYZ1234567"


def test_parse_unquoted():
    text = "openrouter:sk-abcdefghij groq:gsk_1234567890"
    keys = parse_keys(text)
    assert keys["openrouter"] == "sk-abcdefghij"
    assert keys["groq"] == "gsk_1234567890"
