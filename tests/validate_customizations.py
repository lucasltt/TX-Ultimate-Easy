"""Validate the fork's public configuration contract without QEMU or an ESP32 toolchain.

Run with the Python environment containing ESPHome 2026.11.0 or later:
    python tests/validate_customizations.py

ESPHome processes the actual local packages, validates their schema and generates
C++ for deterministic EU/US, cover and instant-click builds. This does not compile
or execute firmware.
"""

from pathlib import Path
import argparse
import math
import subprocess
import sys

import yaml


REPO = Path(__file__).resolve().parents[1]
TARGETS = ("eu", "us", "cover", "instant", "core")


class ConfigurationLoader(yaml.SafeLoader):
    """Read ESPHome's validated YAML while retaining tagged lambdas as strings."""


def _tagged_value(loader, _tag, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_mapping(node)


ConfigurationLoader.add_multi_constructor("!", _tagged_value)


def _run_esphome(*arguments):
    result = subprocess.run(
        [sys.executable, "-m", "esphome", *map(str, arguments)],
        cwd=REPO,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"ESPHome {' '.join(map(str, arguments))} failed:\n"
                           f"{result.stderr}\n{result.stdout}")
    return result.stdout


def _by_id(configuration, domain):
    return {str(item["id"]): item for item in configuration[domain] if "id" in item}


def check_contract(configuration, target):
    """Verify user-visible entities/defaults and the existing persisted storage schema."""
    lights = _by_id(configuration, "light")
    gamma = float(configuration["substitutions"]["LIGHT_GAMMA_CORRECT"])
    for light in lights.values():
        if light["platform"] in ("rgb", "partition", "esp32_rmt_led_strip"):
            assert math.isclose(float(light["gamma_correct"]), gamma), light["id"]
    for side in ("bottom", "left", "right", "top"):
        light = lights[f"light_{side}"]
        assert light["name"] == f"Light - {side.title()}"
        assert light["internal"] is False, side
        assert light["disabled_by_default"] is False, side
        assert light["entity_category"] == "config", side
        assert light["restore_mode"] == "ALWAYS_OFF", side
    palette = lights["light_led_palette_all"]
    assert palette["name"] == "LED Palette - All"
    assert palette.get("internal", False) is False
    assert palette["disabled_by_default"] is False
    assert palette["entity_category"] == "config"

    globals_by_id = _by_id(configuration, "globals")
    for name in ("bottom", "left", "right", "top", "all"):
        stored = globals_by_id[f"led_{name}_state"]
        assert stored["type"] == "uint32_t"
        assert stored["restore_value"] is True
        assert str(stored["initial_value"]) == "4294967295"
    power = globals_by_id["led_top_bottom_power"]
    assert power["type"] == "uint8_t"
    assert power["restore_value"] is True
    assert str(power["initial_value"]) == "0"

    switches = _by_id(configuration, "switch")
    unified = switches["sw_touch_unified_button_action"]
    assert unified["name"] == "Touch - Unified button action"
    assert unified["internal"] is False
    assert unified["disabled_by_default"] is False
    assert unified["restore_mode"] == "RESTORE_DEFAULT_OFF"
    if target == "core":
        assert "sw_night_mode_suppress_relay_leds" not in switches
    else:
        assert switches["sw_night_mode_suppress_relay_leds"]["restore_mode"] == "RESTORE_DEFAULT_ON"

    # Separate partitions must each retain one complete hook: duplicate YAML keys
    # would be rejected by ESPHome before this contract is inspected.
    assert lights["lights_all"]["on_turn_off"]

    scripts = _by_id(configuration, "script")
    expected_parameters = {
        "button_standard_action": ("button",),
        "button_action": ("button", "action", "count", "position"),
        "button_click_event": ("button", "click_count", "position"),
        "button_long_press_event": ("button", "position"),
    }
    for script_id, parameters in expected_parameters.items():
        assert tuple(scripts[script_id]["parameters"]) == parameters, script_id
    instant_active = target == "instant"
    assert str(configuration["substitutions"]["INSTANT_CLICK_MODE_ACTIVE"]) == str(int(instant_active))
    assert scripts["button_click_event"]["mode"] == ("parallel" if instant_active else "restart")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", nargs="+", choices=TARGETS, default=TARGETS)
    parser.add_argument("--skip-generate", nargs="+", choices=TARGETS, default=())
    arguments = parser.parse_args()
    _run_esphome("version")
    for target in arguments.targets:
        config_path = REPO / ".test" / f"esphome_idf_customizations_{target}.yaml"
        configuration = yaml.load(_run_esphome("config", config_path), Loader=ConfigurationLoader)
        check_contract(configuration, target)
        if target not in arguments.skip_generate:
            _run_esphome("compile", "--only-generate", config_path)
            generation = "C++ generation"
        else:
            generation = "C++ generation skipped"
        print(f"PASS {target}: schema, public entities, persistent storage; {generation}", flush=True)
    print("Runtime behavior requires the QEMU tests or a physical device.")


if __name__ == "__main__":
    main()
