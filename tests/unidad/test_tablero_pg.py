"""El tablero de Metabase copia /mes: los mismos numeros, ni uno distinto.

Con el diciembre de test_mes (5 de diciembre de 2026): Bancolombia
2.586.987, Mastercard 3.589.083 y arriendo el 16, la prima el 18.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from tests.unidad.test_mes import HOY, INGRESOS_DIC, _diciembre

from finanzas.aplicacion import mes, tablero_pg
from finanzas.aplicacion import sobres as _sobres
from finanzas.dominio import fechas

AHORA = datetime(2026, 12, 5, 10, 0, tzinfo=fechas.BOGOTA)


@pytest.fixture
def m(monkeypatch):
    monkeypatch.delenv('MES_JSON', raising=False)
    return mes.modelo({'ingresos': INGRESOS_DIC})


def _filas(m, sobres=None):
    return tablero_pg.filas(_diciembre(m), sobres, AHORA)


def _resumen(m):
    f = _filas(m)['finanzas.mes_resumen']
    assert len(f) == 1
    return dict(zip(tablero_pg.TABLAS['finanzas.mes_resumen'], f[0], strict=True))


def test_cada_fila_tiene_las_columnas_de_su_tabla(m):
    lineas = _sobres.calcular([], HOY)
    for tabla, datos in _filas(m, lineas).items():
        for fila in datos:
            assert len(fila) == len(tablero_pg.TABLAS[tabla]), tabla


def test_el_resumen_dice_lo_mismo_que_mes(m):
    x = _diciembre(m)
    r = _resumen(m)
    assert r['saldo'] == 2_586_987
    assert r['libre_vivir'] == round(x.disponible.libre('Vivir'))
    assert r['libre_antojos'] == round(x.disponible.libre('Antojos'))
    assert r['a_nu'] == round(x.a_nu())
    assert r['fondo_fin_de_mes'] == round(x.fondo + x.a_nu())


def test_el_punto_bajo_es_el_16_despues_de_arriendo_y_mastercard(m):
    r = _resumen(m)
    assert r['punto_bajo_fecha'] == date(2026, 12, 16)
    assert r['punto_bajo'] < 1_000_000


def test_lo_por_pagar_no_cuenta_lo_ya_pagado(m):
    r = _resumen(m)
    x = _diciembre(m)
    pendiente = sum(-e.monto for e in x.eventos if not e.hecho and e.monto < 0)
    assert r['por_pagar'] == round(pendiente)
    assert all(e.concepto != 'VISA' for e in x.eventos if not e.hecho)


def test_el_saldo_diario_ya_descuenta_lo_que_va_a_nu(m):
    dias = _filas(m)['finanzas.mes_dia']
    x = _diciembre(m)
    fin = dias[-1]
    assert fin[0] == date(2026, 12, 31)
    s = mes.serie(HOY, x.saldo, x.eventos)
    assert fin[1] == round(s[fin[0]] - x.a_nu())
    assert min(d[1] for d in dias if d[0].day >= 16) >= 0
    assert fin[2] == x.modelo.colchon
    assert 'Arriendo nuevo' in next(d[3] for d in dias if d[0] == date(2026, 12, 16))


def test_eventos_en_orden_y_con_los_traslados_a_nu(m):
    ev = _filas(m)['finanzas.mes_evento']
    assert [e[0] for e in ev] == list(range(1, len(ev) + 1))
    assert [e[1] for e in ev] == sorted(e[1] for e in ev)
    nu = [e for e in ev if e[2] == 'A Nu']
    assert nu and all(e[4] <= 0 for e in nu)
    visa = next(e for e in ev if e[3] == 'VISA')
    assert visa[5] == 'pagado'


def test_esencial_no_sale_negativo_y_antojos_dice_lo_planeado(m):
    b = {r[1]: r for r in _filas(m)['finanzas.mes_bolsillo']}
    assert b['Vivir'][0] == 1, 'lo de cada dia va primero'
    assert b['Esencial'][5] == 0
    assert b['Antojos'][4] == 450_000  # zapatos + perfume apartados
    assert b['Antojos'][5] == 1_403_290 - 450_000


def test_sin_facturas_no_se_toca_la_tabla_de_sobres(m, monkeypatch):
    escritas = []
    monkeypatch.setattr(
        tablero_pg.postgres, 'cargar', lambda t, c, f: escritas.append(t) or 0
    )
    tablero_pg.cargar(_diciembre(m), None, AHORA)
    assert 'finanzas.mercado_sobre' not in escritas
    assert 'finanzas.mes_resumen' in escritas
