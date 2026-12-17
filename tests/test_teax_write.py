from pathlib import Path

import pytest

from siprotec_toolkit.core import settings_diff as sd
from siprotec_toolkit.formats import teax
from siprotec_toolkit.formats.teax_write import TeaXEditError, edit_file, set_value

FIX = Path(__file__).parent / "fixtures" / "teax"


def test_edit_changes_only_that_value(tmp_path):
    out = tmp_path / "edited.teax"
    edit_file(FIX / "before.teax", out, [("901.1.100", "0.25")])
    changes = sd.diff(teax.load(FIX / "before.teax"), teax.load(out))
    assert [(c.name, c.group, c.before, c.after) for c in changes] == [("Slope 1", 1, "0.3", "0.25")]
    a, b = (FIX / "before.teax").read_text(), out.read_text()
    assert b == a.replace('value="0.3"/><s5:Group index="2"', 'value="0.25"/><s5:Group index="2"', 1)


def test_group_two_and_val_import():
    text = (FIX / "before.teax").read_text()
    new = set_value(text, "901.1.100", "40", group=2, val_import=True)
    assert 'value="40"' in new and 'valImport="true" visibleUniqueId="901.1.100"' in new


def test_unknown_uid_and_overwrite_refused(tmp_path):
    with pytest.raises(TeaXEditError):
        set_value((FIX / "before.teax").read_text(), "9.9.9", "1")
    with pytest.raises(TeaXEditError):
        edit_file(FIX / "before.teax", FIX / "before.teax", [("901.1.100", "0.25")])
