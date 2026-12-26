"""/planes, /quiero, /compre, el /pendientes de Juan y sus avisos, contra una
base de verdad. Telegram y Firefly son dobles."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

import pytest

from finanzas.adaptadores import db, firefly
from finanzas.adaptadores.almacen import Almacen
from finanzas.aplicacion import compras, mes
from finanzas.aplicacion import disponible as d
from finanzas.dominio import fechas
from finanzas.entrada import avisos, bot

HOY = date(2026, 12, 5)


class TelegramFalso:
    class TelegramError(Exception):
        pass

    def __init__(self):
        self.enviados: list[tuple[str, str, list]] = []
        self.editados: list[tuple[str, int, str]] = []
        self.avisos: list[str] = []
        self.n = 1000

    def enviar(self, chat, texto, botones=None, modo='HTML'):
        self.n += 1
        self.enviados.append((str(chat), texto, botones or []))
        return {'message_id': self.n}

    def editar(self, chat, mid, texto, botones=None, modo='HTML'):
        self.editados.append((str(chat), mid, texto))

    def responder_callback(self, cq_id, texto=None, alerta=False):
        self.avisos.append(texto or '')


DISP = d.calcular(
    HOY,
    [
        {'nombre': 'Antojos', 'limite': 1_403_290, 'gastado': 0},
        {'nombre': 'Vivir', 'limite': 1_200_000, 'gastado': 198_381},
    ],
    [],
    1_200_000,
)


@pytest.fixture
def mundo(monkeypatch):
    cx = sqlite3.connect(':memory:')
    cx.row_factory = sqlite3.Row
    cx.execute('PRAGMA foreign_keys = ON')
    alm = Almacen(cx)
    alm.inicializar(db.ESQUEMA, db.MIGRACIONES)
    juan = alm.guardar_usuario('Juan', 'https://f', '', '555')
    otra = alm.guardar_usuario('Otra', 'https://f', '', '999')
    tg = TelegramFalso()
    monkeypatch.setattr(bot, 'telegram', tg)
    monkeypatch.setattr(avisos, 'telegram', tg)
    monkeypatch.setattr(bot.ia, 'disponible', lambda: False)
    monkeypatch.setattr(bot, 'chats_autorizados', lambda: {'555', '999'})
    monkeypatch.setattr(fechas, 'hoy', lambda tz=None: HOY)
    monkeypatch.delenv('MODO_JUAN', raising=False)
    monkeypatch.delenv('MES_JSON', raising=False)

    def sin_firefly(*_a, **_k):
        raise firefly.ApiError(0, 'sin firefly en las pruebas')

    monkeypatch.setattr(firefly, 'call', sin_firefly)
    monkeypatch.setattr(
        mes, 'disponible_de', lambda alm, uid, hoy=None, cx=None: (mes.modelo(), DISP)
    )
    return alm, tg, juan, otra


def _msg(alm, texto, chat='555'):
    bot.manejar_update(
        alm.cx, {'message': {'message_id': 5, 'chat': {'id': chat}, 'text': texto}}
    )


def _toque(alm, dato, chat='555'):
    bot.manejar_update(
        alm.cx,
        {
            'callback_query': {
                'id': 'q',
                'data': dato,
                'message': {'message_id': 77, 'chat': {'id': chat}},
            }
        },
    )


class TestLaMigracion:
    def test_siembra_los_regalos_de_diciembre_una_vez(self, mundo):
        alm, _tg, juan, otra = mundo
        sql = (db.MIGRACIONES / '009_compras_planeadas.sql').read_text(encoding='utf-8')
        # En la base de prueba Juan nace despues de migrar; en produccion ya
        # existia. Se corre de nuevo para ver la siembra y que no se repita.
        alm.cx.executescript(sql)
        alm.cx.executescript(sql)
        lista = compras.de(alm, juan)
        assert [(c.nombre, c.precio, c.mes, c.presupuesto) for c in lista] == [
            ('Zapatos para Mariana', 150_000, '2026-12', 'Antojos'),
            ('Perfume para Mariana', 300_000, '2026-12', 'Antojos'),
        ]
        assert compras.de(alm, otra) == []


class TestQuieroYCompre:
    def test_quiero_lo_anota_y_dice_lo_libre(self, mundo):
        alm, tg, juan, _ = mundo
        _msg(alm, '/quiero audífonos 250k')
        (c,) = compras.de(alm, juan)
        assert (c.nombre, c.precio, c.mes, c.presupuesto) == (
            'Audífonos',
            250_000,
            '2026-12',
            'Antojos',
        )
        assert 'Anotado' in tg.enviados[-1][1]
        assert 'libres de verdad' in tg.enviados[-1][1]

    def test_quiero_sin_precio_explica(self, mundo):
        alm, tg, juan, _ = mundo
        _msg(alm, '/quiero un sofá')
        assert compras.de(alm, juan) == []
        assert 'Dime qué y cuánto' in tg.enviados[-1][1]

    def test_compre_marca_y_deja_de_apartar(self, mundo):
        alm, tg, juan, _ = mundo
        _msg(alm, '/quiero zapatos para Mariana 150000')
        _msg(alm, '/compre zapatos')
        (c,) = compras.de(alm, juan)
        assert c.hecha
        assert compras.reservas(compras.de(alm, juan), '2026-12') == {}
        assert 'hecho' in tg.enviados[-1][1]

    def test_compre_ambiguo_pregunta_con_botones(self, mundo):
        alm, tg, juan, _ = mundo
        _msg(alm, '/quiero zapatos para Mariana 150000')
        _msg(alm, '/quiero perfume para Mariana 300000')
        _msg(alm, '/compre mariana')
        assert '¿Cuál' in tg.enviados[-1][1]
        assert len(tg.enviados[-1][2]) == 2
        assert not any(c.hecha for c in compras.de(alm, juan))

    def test_el_boton_de_planes_la_marca(self, mundo):
        alm, tg, juan, _ = mundo
        _msg(alm, '/quiero perfume 300k')
        (c,) = compras.de(alm, juan)
        _msg(alm, '/planes')
        assert ('✅ Perfume', f'pc:{c.id}:0') in [
            b for fila in tg.enviados[-1][2] for b in fila
        ]
        _toque(alm, f'pc:{c.id}:0')
        assert compras.de(alm, juan)[0].hecha
        assert tg.editados, 'el mensaje de /planes se redibuja'

    def test_el_boton_de_otro_no_sirve(self, mundo):
        alm, tg, _juan, otra = mundo
        cid = alm.guardar_compra_planeada(
            otra, 'Lo de otra', 1000, '2026-12', 'Antojos'
        )
        _toque(alm, f'pc:{cid}:0')
        assert tg.avisos == ['eso no es tuyo']
        assert not alm.compra_planeada(cid)['hecha']

    def test_planes_es_de_juan(self, mundo):
        alm, tg, *_ = mundo
        _msg(alm, '/planes', chat='999')
        assert tg.enviados[-1][1] == 'Esto todavía es solo de Juan.'


def _pendiente(alm, uid, eid, tipo, contraparte, pregunta='categoria'):
    bid = alm.guardar_buzon(uid, 'graph', f'{uid}@x.com')
    cid, _ = alm.guardar_correo(bid, f'<{eid}>', 'banco', 'Alerta', '2026-12-03', 'x')
    libro = alm.guardar_libro(
        uid, 'personal', 'Personal', 'firefly', 'https://f', 'FIREFLY_TOKEN'
    )
    pid, _ = alm.crear_pendiente(
        correo_id=cid,
        usuario_id=uid,
        libro_id=libro,
        destino_por='unico',
        tipo=tipo,
        fecha='2026-12-03',
        valor=-250_000.0,
        contraparte=contraparte,
        external_id=f'bc-{eid}',
        estado='publicado',
        pregunta=pregunta,
    )
    alm.cx.commit()
    return pid


class TestPendientesDeJuan:
    def test_solo_las_transferencias_sin_identificar(self, mundo):
        alm, tg, juan, _ = mundo
        _pendiente(alm, juan, 't1', 'transferencia_salida', 'CTA 6985')
        _pendiente(alm, juan, 'q1', 'pago_qr', 'QR 3104567890')
        _pendiente(alm, juan, 'c1', 'compra_tarjeta', 'TIERRAGRO')
        _msg(alm, '/pendientes')
        textos = '\n'.join(t for _, t, _b in tg.enviados)
        assert '6985' in textos and '3104567890' in textos
        assert 'TIERRAGRO' not in textos
        assert len(tg.enviados) == 2

    def test_sin_nada_lo_dice(self, mundo):
        alm, tg, *_ = mundo
        _msg(alm, '/pendientes')
        assert 'No hay transferencias sin identificar' in tg.enviados[-1][1]


class TestLaRacha:
    def test_dos_grandes_avisan_una_vez(self, mundo, monkeypatch):
        alm, tg, *_ = mundo
        h = datetime(2027, 2, 12, 11, 0, tzinfo=fechas.BOGOTA)
        compras_ = [
            {
                'fecha': date(2027, 2, dia),
                'monto': 200_000.0,
                'presupuesto': 'Antojos',
                'tipo': 'withdrawal',
            }
            for dia in (8, 11)
        ]
        monkeypatch.setattr(mes, '_movimientos', lambda *_a: compras_)
        monkeypatch.setattr(avisos, '_ultima_revision', {})
        assert avisos.de_juan(alm.cx, h) == ['racha:2027-02-12']
        assert 'Van 2 compras grandes' in tg.enviados[-1][1]
        monkeypatch.setattr(avisos, '_ultima_revision', {})
        assert avisos.de_juan(alm.cx, h.replace(day=13)) == []


class TestMercadoDeLaQuincena:
    def test_avisa_una_vez_por_quincena(self, mundo, monkeypatch):
        alm, tg, *_ = mundo

        def compra(dia, monto):
            return {
                'fecha': date(2027, 2, dia),
                'monto': float(monto),
                'categoria': 'Mercado',
                'presupuesto': 'Esencial',
                'tipo': 'withdrawal',
            }

        gastos = [compra(3, 350_000), compra(9, 250_000)]
        monkeypatch.setattr(mes, '_movimientos', lambda *_a: gastos)

        def revisar(dia):
            monkeypatch.setattr(avisos, '_ultima_revision', {})
            h = datetime(2027, 2, dia, 11, 0, tzinfo=fechas.BOGOTA)
            return [k for k in avisos.de_juan(alm.cx, h) if k.startswith('mercado')]

        assert revisar(9) == [], 'justo en el tope no avisa'
        gastos.append(compra(11, 40_000))
        assert revisar(11) == ['mercado:2027-02-01']
        assert '$640.000 esta quincena' in tg.enviados[-1][1]
        assert revisar(12) == [], 'una vez por quincena'
        gastos.append(compra(17, 500_000))
        assert revisar(17) == [], 'la otra quincena empieza de cero'
        gastos.append(compra(19, 150_000))
        assert revisar(19) == ['mercado:2027-02-16']

    def test_en_diciembre_no(self):
        g = {
            'fecha': date(2026, 12, 20),
            'monto': 900_000.0,
            'categoria': 'Mercado',
            'tipo': 'withdrawal',
        }
        assert mes.mercado_pasado([g], date(2026, 12, 26)) is None


class TestAvisos:
    @pytest.fixture
    def mes_falso(self, monkeypatch):
        """El mes del 15 de diciembre, sin Firefly."""
        m = mes.modelo()
        h = date(2026, 12, 15)
        x = mes.armar(
            m,
            h,
            DISP,
            7_135_368,
            mes.ingresos_del_mes(m, h, [(h, 4_083_630), (h, 635_001)]),
            [mes.Evento(date(2026, 12, 16), 'Mastercard', -3_589_083, tipo='tarjeta')],
            18_876_767,
        )
        monkeypatch.setattr(mes, 'leer', lambda alm, uid, hoy=None, cx=None: x)
        monkeypatch.setattr(mes, 'llego_nomina', lambda m, hoy: False)
        return x

    def test_la_quincena_sale_una_vez(self, mundo, mes_falso):
        alm, tg, *_ = mundo
        a_las_9 = datetime(2026, 12, 15, 9, 5, tzinfo=fechas.BOGOTA)
        assert avisos.de_juan(alm.cx, a_las_9) == ['quincena']
        assert avisos.de_juan(alm.cx, a_las_9.replace(hour=12)) == []
        (chat, texto, _b) = tg.enviados[0]
        assert chat == '555' and 'Mastercard $3.589.083' in texto

    def test_de_noche_nada(self, mundo, mes_falso, monkeypatch):
        alm, tg, *_ = mundo
        # conftest lo deja siempre de dia; aqui vuelve el silencio de 22 a 7.
        monkeypatch.setattr(
            bot,
            '_es_de_noche',
            lambda hora=None: hora >= bot.SILENCIO_DESDE or hora < bot.SILENCIO_HASTA,
        )
        noche = datetime(2026, 12, 15, 23, 0, tzinfo=fechas.BOGOTA)
        assert avisos.de_juan(alm.cx, noche) == []
        assert tg.enviados == []

    def test_un_dia_cualquiera_nada(self, mundo, mes_falso):
        alm, _tg, *_ = mundo
        martes = datetime(2026, 12, 8, 11, 0, tzinfo=fechas.BOGOTA)
        assert avisos.de_juan(alm.cx, martes) == []

    def test_modo_antes_apaga_los_avisos(self, mundo, mes_falso, monkeypatch):
        alm, _tg, *_ = mundo
        monkeypatch.setenv('MODO_JUAN', 'antes')
        a_las_9 = datetime(2026, 12, 15, 9, 5, tzinfo=fechas.BOGOTA)
        assert avisos.de_juan(alm.cx, a_las_9) == []

    def test_alerta_de_presupuesto_una_vez_por_mes(self, mundo, monkeypatch):
        alm, tg, *_ = mundo
        lleno = d.calcular(
            HOY, [{'nombre': 'Vivir', 'limite': 1_200_000, 'gastado': 1_000_000}], [], 0
        )
        monkeypatch.setattr(
            mes,
            'disponible_de',
            lambda alm, uid, hoy=None, cx=None: (mes.modelo(), lleno),
        )
        monkeypatch.setattr(avisos, '_ultima_revision', {})
        martes = datetime(2026, 12, 8, 11, 0, tzinfo=fechas.BOGOTA)
        assert avisos.de_juan(alm.cx, martes) == ['bolsillo:2026-12:Vivir:80']
        assert 'Vivir va en 83%' in tg.enviados[-1][1]
        monkeypatch.setattr(avisos, '_ultima_revision', {})
        assert avisos.de_juan(alm.cx, martes.replace(hour=15)) == []
