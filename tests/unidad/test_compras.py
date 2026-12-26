"""Las compras planeadas: «/quiero audifonos 250k enero» y «/compre zapatos»."""

from __future__ import annotations

from datetime import date

import pytest

from finanzas.aplicacion import compras

HOY = date(2026, 12, 5)


@pytest.mark.parametrize(
    ('texto', 'nombre', 'precio', 'mes', 'presupuesto'),
    [
        ('audífonos 250k', 'Audífonos', 250_000, '2026-12', 'Antojos'),
        (
            'Zapatos para Mariana 150000',
            'Zapatos para Mariana',
            150_000,
            '2026-12',
            'Antojos',
        ),
        ('sofá 1,2M marzo', 'Sofá', 1_200_000, '2027-03', 'Antojos'),
        ('monitor 800.000 2027-03', 'Monitor', 800_000, '2027-03', 'Antojos'),
        ('un perfume 300 mil diciembre', 'Perfume', 300_000, '2026-12', 'Antojos'),
        ('2 sillas 300k enero', '2 sillas', 300_000, '2027-01', 'Antojos'),
        ('PS5 2,5M sin mes', 'PS5', 2_500_000, None, 'Antojos'),
        (
            'cena de aniversario 400k',
            'Cena de aniversario',
            400_000,
            '2026-12',
            'Vivir',
        ),
        ('viaje 3M mes que viene', 'Viaje', 3_000_000, '2027-01', 'Antojos'),
        ('mercado grande 500k', 'Mercado grande', 500_000, '2026-12', 'Esencial'),
    ],
)
def test_lee_el_pedido(texto, nombre, precio, mes, presupuesto):
    p = compras.leer_pedido(texto, HOY)
    assert p == compras.Pedido(nombre, precio, mes, presupuesto)


@pytest.mark.parametrize('texto', ['', 'audifonos', '250k'])
def test_sin_nombre_o_sin_precio_no_hay_pedido(texto):
    assert compras.leer_pedido(texto, HOY) is None


def test_el_mes_por_nombre_es_el_proximo():
    assert compras.leer_pedido('tenis 200k noviembre', HOY).mes == '2027-11'
    assert compras.leer_pedido('tenis 200k diciembre', HOY).mes == '2026-12'


LISTA = [
    compras.Compra(1, 'Zapatos para Mariana', 150_000, '2026-12', 'Antojos', False),
    compras.Compra(2, 'Perfume para Mariana', 300_000, '2026-12', 'Antojos', False),
    compras.Compra(3, 'Sofá', 1_200_000, '2027-03', 'Antojos', False),
    compras.Compra(4, 'Audífonos', 250_000, '2026-12', 'Antojos', True),
    compras.Compra(5, 'Cena', 400_000, '2026-12', 'Vivir', False),
]


def test_reservas_solo_del_mes_y_sin_hacer():
    assert compras.reservas(LISTA, '2026-12') == {'Antojos': 450_000, 'Vivir': 400_000}
    assert compras.reservas(LISTA, '2027-03') == {'Antojos': 1_200_000}


@pytest.mark.parametrize(
    ('texto', 'ids'),
    [
        ('zapatos', [1]),
        ('el perfume', [2]),
        ('mariana', [1, 2]),
        ('sofa', [3]),
        ('audifonos', []),  # ya estaba hecha
        ('nevera', []),
    ],
)
def test_compre_encuentra_la_compra(texto, ids):
    assert [c.id for c in compras.buscar(LISTA, texto)] == ids


def test_texto_planes():
    ideas = [compras.Idea('Bicicleta', 2_000_000, 0)]
    t = compras.texto_planes(LISTA, HOY, {'Antojos': 953_290}, ideas)
    assert '<b>Diciembre 2026</b>' in t and '<b>Marzo 2027</b>' in t
    assert '⬜ Zapatos para Mariana — $150.000 · Cosas grandes' in t
    assert '✅ Audífonos' in t
    assert 'Apartado en Cosas grandes: $450.000 · libre de verdad $953.000' in t
    assert '• Bicicleta — $2.000.000' in t
    assert t.index('Diciembre') < t.index('Marzo') < t.index('Sin mes')


def test_botones_solo_de_este_mes_y_el_siguiente():
    datos = [d for ((_, d),) in compras.botones_planes(LISTA, HOY)]
    assert datos == ['pc:1:0', 'pc:2:0', 'pc:5:0']
