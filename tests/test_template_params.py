import importlib.util
import json
from pathlib import Path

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
