from src.config import Config


def test_mandates_do_not_gate_tools_behind_watchers():
    text = Config.TECHNICAL_MANDATES.lower()
    assert "require background watchers" not in text
    assert "/watch" not in text
    assert "/autowatch" not in text


def test_mandates_are_numbered_without_gaps():
    import re
    nums = [int(n) for n in re.findall(r'"(\d+)\. ', Config.TECHNICAL_MANDATES)]
    assert nums == list(range(1, len(nums) + 1))
