"""Limpieza diaria a las 5 a. m. (28 dic 2026)."""
from datetime import datetime

import pytest

from app import store


@pytest.fixture()
def reloj(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(store, "_CONFIG_PATH", str(tmp_path / "printers.json"))
    store._history.clear()
    store._printers.clear()

    def poner(txt):
        monkeypatch.setattr(store, "_ahora", lambda: datetime.fromisoformat(txt))
    return poner


def _n():
    return len(store.get_history("ensalada"))


def test_se_borra_lo_de_ayer_aceptado_o_no(reloj):
    reloj("2026-12-28 20:00:00")
    for _ in range(3):
        store.record_ticket("ensalada", [], 1, "x")
    store.set_estado("ensalada", store.get_history("ensalada")[0]["id"], "aceptado")
    reloj("2026-12-29 04:59:59")
    assert _n() == 3  # la noche sigue entera pasada la medianoche
    reloj("2026-12-29 05:00:00")
    assert _n() == 0 and store.list_printers() == ["ensalada"]


def test_lo_de_hoy_no_se_toca(reloj):
    reloj("2026-12-31 23:50:00")
    store.record_ticket("ensalada", [], 1, "x")
    reloj("2027-01-01 01:30:00")
    store.record_ticket("ensalada", [], 1, "x")
    assert _n() == 2
    reloj("2027-01-01 12:00:00")
    store.record_ticket("ensalada", [], 1, "x")
    assert _n() == 1
    assert len(store.snapshot()["printers"][0]["history"]) == 1
