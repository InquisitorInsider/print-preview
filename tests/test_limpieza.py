"""Todas las comandas, 24 horas (28 dic 2026)."""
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


def test_entran_todas_las_del_dia(reloj):
    reloj("2026-12-31 20:00:00")
    for i in range(100):
        store.record_ticket("ensalada", [{"type": "text", "text": f"#{i}"}], 1, "x")
    assert _n() == 100 and store.get_history("ensalada")[-1]["blocks"][0]["text"] == "#0"


def test_cada_una_se_borra_a_sus_24_horas_aceptada_o_no(reloj):
    reloj("2026-12-31 20:00:00")
    store.record_ticket("ensalada", [], 1, "x")
    store.record_ticket("ensalada", [], 1, "x")
    store.set_estado("ensalada", store.get_history("ensalada")[0]["id"], "completado")
    reloj("2026-12-31 23:00:00")
    store.record_ticket("ensalada", [], 1, "x")
    reloj("2027-01-01 19:59:59")
    assert _n() == 3
    reloj("2027-01-01 20:00:00")
    assert _n() == 1 and len(store.snapshot()["printers"][0]["history"]) == 1
    reloj("2027-01-01 23:00:00")
    assert _n() == 0 and store.list_printers() == ["ensalada"]


def test_limpiar_borra_solo_lo_elegido(reloj):
    reloj("2026-12-30 20:00:00")
    store.record_ticket("ensalada", [], 1, "x")
    store.record_ticket("ensalada", [], 1, "x")
    ayer = [t["id"] for t in store.get_history("ensalada")]
    reloj("2026-12-31 12:00:00")
    store.record_ticket("ensalada", [], 1, "x")
    store.record_ticket("otra", [], 1, "x")
    assert store.borrar_tickets("ensalada", ayer) == 2
    assert [t["at"][:10] for t in store.get_history("ensalada")] == ["2026-12-31"]
    assert store.borrar_tickets("ensalada", ayer) == 0
    assert len(store.get_history("otra")) == 1
