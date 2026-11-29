"""The CLI's text helpers: the --json layout keeps the data and puts short plain lists on one line."""

import json

from unicomplex._text import json_text


def test_json_text_is_the_same_data_with_short_plain_lists_on_one_line():
    data = [{"run_id": "20261104-063000", "full": True, "finished": None, "seconds": 1.5,
             "steps": [{"name": "massive", "command": ["subspace", "sync"], "detail": "a \"quoted\" ü"}],
             "empty": [], "nothing": {}, "long": ["x" * 40, "y" * 40, "z" * 40]}]
    text = json_text(data)
    assert json.loads(text) == data
    assert '        "command": ["subspace", "sync"],' in text.splitlines()
    assert '    "empty": [],' in text.splitlines() and '    "nothing": {},' in text.splitlines()
    assert '    "long": [' in text.splitlines()                  # too long for one line: one per line
    assert all(len(line) <= 100 for line in text.splitlines())
    assert json_text({"weekdays": [2, 3, 4, 5, 6]}) == '{\n  "weekdays": [2, 3, 4, 5, 6]\n}'
