"""state.json: progress survives a file that can't be read."""
import json

import pytest

from hideouthelper.state import State


@pytest.mark.parametrize("content", ['{"levels": {"a": 2', '["not", "a", "dict"]', '{"levels": {"a": null}}'])
def test_unreadable_state_is_kept_aside(tmp_path, content):
    path = tmp_path / "state.json"
    path.write_text(content, encoding="utf-8")
    st = State(path)
    assert st.levels == {} and st.have == {}
    copies = list(tmp_path.glob("state.unreadable-*.json"))
    assert len(copies) == 1 and copies[0].read_text(encoding="utf-8") == content
    st.save()  # the next save replaces state.json, the copy stays
    assert copies[0].read_text(encoding="utf-8") == content


def test_good_state_loads(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"levels": {"a": 2}, "hidden": ["b"], "done_quests": ["Q"]}), encoding="utf-8")
    st = State(path)
    assert st.levels == {"a": 2} and st.hidden == {"b"} and st.done_quests == {"Q"}
    assert not list(tmp_path.glob("state.unreadable-*"))
