"""Landing decisions (wave.land_step). Run: python3 -m pytest -q test_wave_land.py (from debt-campaign/wave)."""
import importlib.util, pathlib
spec = importlib.util.spec_from_file_location("wave", pathlib.Path(__file__).with_name("wave.py"))
wave = importlib.util.module_from_spec(spec); spec.loader.exec_module(wave)
step = wave.land_step

def test_passing_gate_goes_to_the_ratchet_never_a_drop():
    assert step("gate", True, {"gate": 0, "ratchet": 0}) == "ratchet"

def test_ratchet_refusal_gets_its_own_repair_even_after_a_gate_repair():
    assert step("ratchet", False, {"gate": 0, "ratchet": 1}) == "repair"

def test_ratchet_refusal_with_repair_spent_drops():
    assert step("ratchet", False, {"gate": 0, "ratchet": 0}) == "drop"

def test_ratchet_ok_lands():
    assert step("ratchet", True, {"gate": 0, "ratchet": 0}) == "land"

def test_lost_update_ref_race_retries():
    assert step("update-ref", False, {"gate": 0, "ratchet": 0}) == "retry"

def test_conflict_defers():
    assert step("conflict", False, {"gate": 1, "ratchet": 1}) == "deferred"

def test_gate_failure_repairs_once_then_drops():
    assert step("gate", False, {"gate": 1, "ratchet": 1}) == "repair"
    assert step("gate", False, {"gate": 0, "ratchet": 1}) == "drop"
