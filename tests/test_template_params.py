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
def test_save_txt_header_uses_settings_records_were_generated_with(tmp_path, monkeypatch, filename):
    from types import SimpleNamespace

    module = load_app(filename)
    generated = {"num_digits": 4, "divisor": 3, "use_sum": False, "sum_divisor": 3,
                 "order": "asc", "template": "TPL-GENERATED"}
    changed = dict(generated, num_digits=5, divisor=7, order="desc", template="TPL-CHANGED")
    out = tmp_path / "out.txt"
    monkeypatch.setattr(module.QFileDialog, "getSaveFileName",
                        staticmethod(lambda *a, **k: (str(out), "")))
    status = []
    fake = SimpleNamespace(
        records=[module.make_record(1002, 3, False, 3)],
        records_settings=generated,
        # the settings dialog was edited after generating
        settings=SimpleNamespace(get_values=lambda: changed),
        status=SimpleNamespace(setText=status.append),
    )
    fake._format_lines = lambda recs, blank=False: module.App._format_lines(fake, recs, blank=blank)

    module.App.save_txt(fake)

    text = out.read_text(encoding="utf-8")
    assert "TPL-GENERATED" in text
    assert "4-" in text and "TPL-CHANGED" not in text
    assert "5-" not in text.split("\n")[2]
