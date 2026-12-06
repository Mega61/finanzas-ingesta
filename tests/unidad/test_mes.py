"""El mes de Juan con los numeros de verdad del 5 de diciembre de 2026.

Bancolombia 2.586.987, Nu 18.876.767, la Mastercard de noviembre 3.589.083
para el 16, la Rappicard 170.250, la VISA y la AMEX ya pagadas. Antojos con
1.403.290 (lo que rodo de noviembre) y nada gastado, Vivir 1,2M con 198.381,
Esencial con 144.659, Imprevistos 383.550 con 160.000. Y los regalos de
Mariana planeados: zapatos 150.000 y perfume 300.000, de Antojos.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from finanzas.aplicacion import compras, mes
from finanzas.aplicacion import disponible as d

HOY = date(2026, 12, 5)
ESTADO = [
    {'nombre': 'Esencial', 'limite': 3_970_000, 'gastado': 144_659},
    {'nombre': 'Vivir', 'limite': 1_200_000, 'gastado': 198_381},
    {'nombre': 'Antojos', 'limite': 1_403_290, 'gastado': 0},
    {'nombre': 'Imprevistos Esenciales', 'limite': 383_550, 'gastado': 160_000},
    {'nombre': 'Costos Financieros', 'limite': 90_000, 'gastado': 0},
]
CUENTAS = [
    d.Cuenta('Arriendo nuevo', 2_753_612, date(2026, 12, 16), 'Esencial'),
    d.Cuenta('Internet Somos', 75_000, date(2026, 12, 20), 'Esencial'),
    d.Cuenta('Factura EPM', 450_000, date(2026, 12, 22), 'Esencial'),
]
REGALOS = [
    compras.Compra(1, 'Zapatos para Mariana', 150_000, '2026-12', 'Antojos', False),
    compras.Compra(2, 'Perfume para Mariana', 300_000, '2026-12', 'Antojos', False),
]


@pytest.fixture
def m(monkeypatch):
    monkeypatch.delenv('MES_JSON', raising=False)
    return mes.modelo()


def _disp(m, hoy=HOY, lista=REGALOS, estado=ESTADO, cuentas=CUENTAS, mercado=144_659):
    return d.calcular(
        hoy,
        estado,
        cuentas,
        mercado,
        meta_mercado=1_200_000,
        reservas=compras.reservas(lista, compras.mes_de(hoy)),
        aporte=mes.aporte_del_mes(m, hoy),
    )


def _tarjetas(m, hoy=HOY):
    visa, master, amex, rappi = m.tarjetas
    return [
        e
        for e in (
            mes.pago_de_tarjeta(visa, hoy, 1_000_000, 1_000_000, 300_000),
            mes.pago_de_tarjeta(master, hoy, 3_589_083, 0, 4_000_000),
            mes.pago_de_tarjeta(amex, hoy, 500_000, 500_000, 100_000),
            mes.pago_de_tarjeta(rappi, hoy, 0, 0, 170_250),
        )
        if e
    ]


def _diciembre(m):
    return mes.armar(
        m,
        HOY,
        _disp(m),
        2_586_987,
        mes.ingresos_del_mes(m, HOY, []),
        _tarjetas(m),
        18_876_767,
        REGALOS,
    )


class TestLibreDeVerdad:
    def test_los_planes_apartan_en_su_presupuesto(self, m):
        x = _disp(m)
        assert x.bolsillos['Antojos'].reservado == 450_000
        assert x.libre('Antojos') == pytest.approx(1_403_290 - 450_000)

    def test_un_plan_de_otro_mes_no_aparta_todavia(self, m):
        otro = [compras.Compra(3, 'Sofá', 1_200_000, '2027-03', 'Antojos', False)]
        assert _disp(m, lista=otro).libre('Antojos') == pytest.approx(1_403_290)

    def test_un_plan_hecho_ya_no_aparta(self, m):
        hecho = [compras.Compra(1, 'Zapatos', 150_000, '2026-12', 'Antojos', True)]
        assert _disp(m, lista=hecho).bolsillos['Antojos'].reservado == 0

    def test_el_hueco_de_esencial_lo_tapa_primero_mariana(self, m):
        x = _disp(m)
        # 3.970.000 - 144.659 gastado - 3.278.612 de cuentas - 1.055.341 de
        # mercado que falta = -508.612; diciembre ella pone 635.001.
        assert x.hueco == pytest.approx(508_612)
        assert x.cubierto_por == [(d.APORTE, pytest.approx(508_612))]
        assert x.libre('Imprevistos Esenciales') == pytest.approx(223_550)
        assert x.libre('Vivir') == pytest.approx(1_001_619)
        assert x.por_dia() == pytest.approx(1_001_619 / 27)

    def test_sin_aporte_sale_de_imprevistos_luego_antojos_luego_vivir(self, m):
        x = d.calcular(HOY, ESTADO, CUENTAS, 144_659, meta_mercado=1_200_000, aporte=0)
        assert [n for n, _ in x.cubierto_por] == ['Imprevistos Esenciales', 'Antojos']
        assert x.libre('Imprevistos Esenciales') == 0
        assert x.libre('Antojos') == pytest.approx(1_403_290 - (508_612 - 223_550))
        assert x.libre('Vivir') == pytest.approx(1_001_619), 'Vivir no se toca'

    def test_puedo_descuenta_los_planes_y_lo_dice(self, m):
        x = _disp(m)
        r = d.puedo(x, 1_000_000, 'Antojos')
        assert not r.cabe, 'con 1,4M de tope pero 450k ya planeados, 1M no cabe'
        t = d.texto_puedo(x, r, 1_000_000)
        assert t.startswith('❌') and 'planes' in t

    def test_usado_cuenta_lo_comprometido(self, m):
        x = _disp(m)
        assert x.bolsillos['Antojos'].usado == pytest.approx(450_000 / 1_403_290)


class TestLoQueEntraYSale:
    def test_diciembre_trae_aporte_reducido_y_prima(self, m):
        ingresos = mes.ingresos_del_mes(m, HOY, [])
        assert [(e.fecha.day, e.concepto, e.monto) for e in ingresos] == [
            (15, 'Quincena', 4_083_630),
            (15, 'Aporte Mariana', 635_001),
            (18, 'Prima', 3_600_000),  # el 20 es domingo: llega el viernes
            (30, 'Quincena', 4_083_630),
        ]

    def test_enero_sin_prima_y_con_el_aporte_de_siempre(self, m):
        ingresos = mes.ingresos_del_mes(m, date(2027, 1, 5), [])
        assert [e.concepto for e in ingresos] == [
            'Quincena',
            'Aporte Mariana',
            'Quincena',
        ]
        assert ingresos[1].monto == 800_000

    def test_lo_que_llego_se_marca_y_un_deposito_no_cubre_dos(self, m):
        h = date(2026, 12, 15)
        ingresos = mes.ingresos_del_mes(m, h, [(h, 4_083_630), (h, 635_001)])
        hechos = {e.concepto: e.hecho for e in ingresos}
        assert hechos['Aporte Mariana'] is True
        quincenas = [e.hecho for e in ingresos if e.concepto == 'Quincena']
        assert quincenas == [True, False]
        assert hechos['Prima'] is False, 'la prima no se queda con la quincena'

    def test_la_tarjeta_paga_lo_del_corte_menos_lo_abonado(self, m):
        _visa, master, _amex, _rappi = m.tarjetas
        e = mes.pago_de_tarjeta(master, HOY, 3_589_083, 0, 4_200_000)
        assert e.fecha == date(2026, 12, 16) and e.monto == -3_589_083
        assert not e.hecho
        pagada = mes.pago_de_tarjeta(master, HOY, 3_589_083, 3_589_083, 600_000)
        assert pagada.hecho

    def test_el_extracto_manda_sobre_firefly(self, m):
        master = m.tarjetas[1]
        e = mes.pago_de_tarjeta(master, HOY, 3_700_000, 0, 0, extracto=3_589_083)
        assert e.monto == -3_589_083

    def test_corte_del_ultimo_dia(self, m):
        master = m.tarjetas[1]
        assert master.corte_antes_de(date(2026, 12, 16)) == date(2026, 11, 30)
        visa = m.tarjetas[0]
        assert visa.corte_antes_de(date(2026, 12, 2)) == date(2026, 11, 16)

    def test_rappicard_va_por_su_saldo(self, m):
        rappi = m.tarjetas[3]
        assert mes.pago_de_tarjeta(rappi, HOY, 0, 0, 170_250).monto == -170_250
        assert mes.pago_de_tarjeta(rappi, HOY, 0, 0, 0) is None


class TestANu:
    def test_diciembre(self, m):
        x = _diciembre(m)
        t = [(t.fecha.day, t.monto, t.motivo) for t in x.traslados]
        # El 16 se van el arriendo y la Mastercard: queda 792.673, por debajo
        # del colchon de mitad de mes (800k): esa quincena no se pasa nada.
        assert t[0] == (15, 0, 'Quincena y Aporte Mariana')
        # Con la prima, lo que sobra sin bajar de 800k hasta el 30 (EPM e
        # internet incluidos).
        assert t[1] == (18, 3_067_000, 'Prima')
        # Y el 31 lo que quede encima de 2M, con la quincena del 30 adentro.
        assert t[2] == (31, 2_884_000, 'fin de mes')
        assert x.a_nu() == 5_951_000

    def test_fin_de_mes_es_saldo_menos_colchon(self, m):
        fin = date(2026, 12, 31)
        # El 31 ya no queda nada por pagar en Firefly.
        x = mes.armar(m, fin, _disp(m, hoy=fin, cuentas=[]), 4_584_303, [], [], 0)
        assert x.traslados == [mes.Traslado(fin, 2_584_000, 'fin de mes')]

    def test_si_no_pasa_del_colchon_no_se_mueve_nada(self, m):
        fin = date(2026, 12, 31)
        x = mes.armar(m, fin, _disp(m, hoy=fin, cuentas=[]), 1_900_000, [], [], 0)
        assert x.traslados[-1].monto == 0
        assert mes.texto_fin_de_mes(x) is None

    def test_lo_que_falta_por_pagar_se_respeta(self, m):
        """Un pago grande despues del ingreso baja lo que se puede pasar."""
        h = date(2027, 1, 14)
        eventos = [
            mes.Evento(date(2027, 1, 15), 'Quincena', 4_000_000, tipo='ingreso'),
            mes.Evento(date(2027, 1, 16), 'Mastercard', -3_000_000, tipo='tarjeta'),
            mes.Evento(date(2027, 1, 29), 'Quincena', 4_000_000, tipo='ingreso'),
        ]
        t = mes.traslados(m, h, 1_000_000, eventos)
        assert t[0].monto == 1_200_000  # 1M + 4M - 3M - 800k
        # El 31: 2M que quedaron - 1,2M pasados + 4M de la quincena - 2M.
        assert t[-1].monto == 2_800_000


class TestRecordatorios:
    @pytest.mark.parametrize(
        ('dia', 'hora', 'esperado'),
        [
            (date(2026, 12, 2), 9, ['tarjeta:VISA']),
            (date(2026, 12, 2), 8, []),
            (date(2026, 12, 10), 9, ['tarjeta:Rappicard']),
            (date(2026, 12, 15), 9, ['quincena']),
            (date(2026, 12, 31), 9, []),
            (date(2026, 12, 31), 18, ['fin_de_mes']),
            (date(2026, 12, 6), 10, ['domingo']),
            (date(2026, 12, 6), 9, []),
            (date(2026, 12, 7), 12, []),
        ],
    )
    def test_que_toca_cada_dia(self, m, dia, hora, esperado):
        assert mes.recordatorios(m, dia, hora) == esperado

    def test_la_quincena_sale_apenas_llega_la_nomina(self, m):
        h = date(2026, 12, 15)
        assert mes.recordatorios(m, h, 7) == []
        assert mes.recordatorios(m, h, 7, llego_nomina=True) == ['quincena']

    def test_fin_de_semana_se_adelanta_al_viernes(self, m):
        # El 15 de noviembre de 2026 es domingo: la quincena llega el 13.
        assert mes.recordatorios(m, date(2026, 11, 13), 9) == ['quincena']
        # La VISA del sabado 2 de enero se recuerda el viernes 1.
        assert 'tarjeta:VISA' in mes.recordatorios(m, date(2027, 1, 1), 9)

    def test_los_dias_se_cambian_con_mes_json(self, monkeypatch):
        monkeypatch.setenv(
            'MES_JSON', json.dumps({'recordatorios': {'dia_quincena': 14}})
        )
        m = mes.modelo()
        assert m.dia_quincena == 14
        assert m.colchon_fin_de_mes == 2_000_000, 'lo demas queda igual'
        assert mes.recordatorios(m, date(2026, 12, 14), 9) == ['quincena']


class TestAlertas:
    def test_cruza_el_80_una_sola_vez(self, m):
        estado = [*ESTADO]
        estado[1] = {'nombre': 'Vivir', 'limite': 1_200_000, 'gastado': 1_000_000}
        x = _disp(m, estado=estado)
        (a,) = mes.alertas(m, x, set())
        assert a[:2] == ('Vivir', 80)
        assert mes.alertas(m, x, set(a[2])) == []

    def test_si_cruza_los_dos_avisa_el_100_y_marca_los_dos(self, m):
        estado = [*ESTADO]
        estado[1] = {'nombre': 'Vivir', 'limite': 1_200_000, 'gastado': 1_250_000}
        x = _disp(m, estado=estado)
        (a,) = mes.alertas(m, x, set())
        assert a[1] == 100
        assert a[2] == ['bolsillo:2026-12:Vivir:80', 'bolsillo:2026-12:Vivir:100']

    def test_los_planes_cuentan_para_el_umbral(self, m):
        caros = [compras.Compra(9, 'TV', 1_200_000, '2026-12', 'Antojos', False)]
        (a,) = mes.alertas(m, _disp(m, lista=caros), set())
        assert a[:2] == ('Antojos', 80)

    def test_esencial_no_alerta_por_estar_comprometido(self, m):
        assert mes.alertas(m, _disp(m), set()) == []


class TestTextos:
    def test_mes(self, m):
        t = mes.texto_mes(_diciembre(m))
        assert 'Diciembre 2026' in t
        assert '15 dic · Aporte Mariana $635.001 ⏳' in t
        assert '16 dic · Mastercard $3.589.083' in t
        assert '✓ ya pagadas: VISA, AMEX' in t
        assert 'Antojos <b>$953.000</b>' in t
        assert '<b>$37.000</b>/día' in t
        assert '⬜ Zapatos para Mariana $150.000 · Antojos' in t
        assert '$18.877.000 de $25.000.000 (76%)' in t
        assert 'Caja' not in t, 'lo del estudio de Mariana no va en el chat de Juan'

    def test_quincena(self, m):
        h = date(2026, 12, 15)
        x = mes.armar(
            m,
            h,
            _disp(m, hoy=h),
            2_586_987 - 170_250 + 4_083_630 + 635_001,
            mes.ingresos_del_mes(m, h, [(h, 4_083_630), (h, 635_001)]),
            [e for e in _tarjetas(m, h) if e.concepto != 'Rappicard'],
            18_876_767,
        )
        t = mes.texto_quincena(x)
        assert 'Arriendo nuevo $2.753.612' in t
        assert 'Mastercard $3.589.083 (pago total)' in t
        assert '✓ ya pagadas: AMEX' in t
        assert 'Esta quincena no pases nada a Nu' in t
        assert '$3.067.000 con Prima (18 dic)' in t
        assert 'Prima' not in t.split('\n')[1], 'la prima no ha llegado ni es hoy'

    def test_visa_pide_el_total(self, m):
        h = date(2026, 12, 1)
        visa = mes.pago_de_tarjeta(m.tarjetas[0], h, 1_000_000, 0, 1_300_000)
        x = mes.armar(m, h, _disp(m, hoy=h), 3_000_000, [], [visa], 0)
        t = mes.texto_tarjeta(x, 'VISA')
        assert 'Paga la VISA: $1.000.000' in t
        assert 'no el mínimo' in t and '36 cuotas' in t

    def test_tarjeta_pagada_no_avisa(self, m):
        assert mes.texto_tarjeta(_diciembre(m), 'VISA') is None

    def test_domingo(self, m):
        x = _diciembre(m)
        x.gastos_semana = [
            {'monto': 198_381, 'presupuesto': 'Vivir'},
            {'monto': 144_659, 'presupuesto': 'Esencial'},
        ]
        sin = [{'valor': -250_000, 'fecha': '2026-12-03', 'contraparte': '6985'}]
        t = mes.texto_domingo(x, sin)
        lineas = t.split('\n')
        assert lineas[1].startswith('1. Gastaste $343.000')
        assert lineas[3] == '3. Esta semana: Rappicard $170.000 el 10.'
        assert '/pendientes' in t
