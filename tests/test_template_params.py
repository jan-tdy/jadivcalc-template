import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_app(filename):
    spec = importlib.util.spec_from_file_location("jadivcalc_template_test", ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("filename", ["jadivcalc_template_en.py", "jadivcalc_template(2).py"])
def test_load_template_ignores_invalid_params_and_keeps_valid_values(tmp_path, filename):
    module = load_app(filename)
    path = tmp_path / "template-math.json"
    path.write_text(json.dumps({
        "params": {
            "num_digits": 4,
            "divisor": 1e20,
            "use_sum": True,
            "sum_divisor": False,
            "order": "random",
        }
    }), encoding="utf-8")

    assert module.load_template(str(path)) == {
        "num_digits": 4,
        "use_sum": True,
        "order": "random",
    }


@pytest.mark.parametrize("filename", ["jadivcalc_template_en.py", "jadivcalc_template(2).py"])
def test_load_template_rejects_wrong_types_and_out_of_range_values(tmp_path, filename):
    module = load_app(filename)
    path = tmp_path / "template-math.json"
    path.write_text(json.dumps({
        "params": {
            "num_digits": 0,
            "divisor": True,
            "use_sum": "true",
            "sum_divisor": 1.5,
            "order": "ascending",
        }
    }), encoding="utf-8")

    assert module.load_template(str(path)) == {}


@pytest.mark.parametrize("filename", ["jadivcalc_template_en.py", "jadivcalc_template(2).py"])
@pytest.mark.parametrize("registry", [[1, 2, 3], ["x"], [None], [[1]], [{"n": [1]}, {"n": {"a": 1}}, {"n": "5"}, {"n": True}]])
def test_used_set_skips_malformed_entries(filename, registry):
    module = load_app(filename)
    assert module.used_set(registry, 3, 0) == set()


@pytest.mark.parametrize("filename", ["jadivcalc_template_en.py", "jadivcalc_template(2).py"])
def test_used_set_mixed_registry_keeps_valid_entries(filename):
    module = load_app(filename)
    registry = [
        1, None, "x",
        {"n": 1234, "divisor": 3, "sum_divisor": 0},
        {"n": 5678, "divisor": 7},
        {"abcd": 4321},
        {"n": [1]},
    ]
    assert module.used_set(registry, 3, 0) == {1234, 4321}


@pytest.mark.parametrize("filename", ["jadivcalc_template_en.py", "jadivcalc_template(2).py"])
def test_template_save_failure_keeps_registered_examples_available(tmp_path, filename, monkeypatch):
    module = load_app(filename)
    used_path = str(tmp_path / "used.json")
    app = Mock()
    app.count.value.return_value = 2
    app.settings.get_values.return_value = {
        "num_digits": 2, "divisor": 3, "use_sum": False, "sum_divisor": 0,
        "order": "asc", "template": "test", "skip_used": True,
        "save_used": True, "used_path": used_path,
        "save_tpl": True, "tpl_path": str(tmp_path / "template.json"),
    }
    messages = Mock()
    monkeypatch.setattr(module, "QMessageBox", messages)
    monkeypatch.setattr(module, "save_template", Mock(side_effect=OSError("disk full")))

    module.App.generate(app)

    registered = module.load_registry(used_path)
    assert [r["n"] for r in registered] == [12, 15]
    app._show.assert_called_once_with(registered)
    assert app.records == registered
    app.btn_txt.setEnabled.assert_called_once_with(True)
    app.btn_txt_blank.setEnabled.assert_called_once_with(True)
    messages.warning.assert_called_once()
    assert "disk full" in messages.warning.call_args.args[-1]
    messages.critical.assert_not_called()
