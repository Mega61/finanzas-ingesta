"""La API del celular contra un servidor HTTP de verdad y una base en disco.

Firefly y /mes son dobles: lo que se prueba es el token, quien puede tocar que
movimiento y que la respuesta llegue a `aplicar_respuesta` como la de Telegram.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import date
from decimal import Decimal
from http.server import ThreadingHTTPServer

import pytest

from finanzas.adaptadores import db, firefly
from finanzas.adaptadores.almacen import Almacen
from finanzas.entrada import api, bot

TOKEN = 'secreto-de-prueba'


def _pendiente(alm, uid, eid, tipo='transferencia_salida', contraparte='Cuenta 123'):
    bid = alm.guardar_buzon(uid, 'graph', f'{uid}-{eid}@x.com')
    cid, _ = alm.guardar_correo(bid, f'<{eid}>', 'banco', 'Alerta', '2026-12-03', 'x')
    libro = alm.guardar_libro(
        uid, f'personal-{eid}', 'Personal', 'firefly', 'https://f', 'FIREFLY_TOKEN'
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
        pregunta='categoria',
    )
    alm.cx.commit()
    return pid


@pytest.fixture
def mundo(tmp_path, monkeypatch):
    ruta = tmp_path / 'f.db'

    def conectar():
        cx = sqlite3.connect(ruta, timeout=30)
        cx.row_factory = sqlite3.Row
        cx.execute('PRAGMA foreign_keys = ON')
        return cx

    cx = conectar()
    alm = Almacen(cx)
    alm.inicializar(db.ESQUEMA, db.MIGRACIONES)
    juan = alm.guardar_usuario('Juan', 'https://f', '', '555')
    otra = alm.guardar_usuario('Otra', 'https://f', '', '999')
    cx.commit()

    monkeypatch.setattr(api.db, 'conectar', conectar)
    monkeypatch.setenv('API_TOKEN', TOKEN)
    monkeypatch.setattr(bot, '_categorias_firefly', lambda: ['Mercado', 'Arriendo'])
    monkeypatch.setattr(bot.ia, 'disponible', lambda: False)

    def sin_firefly(*_a, **_k):
        raise firefly.ApiError(0, 'sin firefly en las pruebas')

    monkeypatch.setattr(firefly, 'call', sin_firefly)
    respuestas = []

    def aplicar(cx, pid, **kw):
        respuestas.append((pid, kw))
        cx.execute('UPDATE pendientes SET pregunta = NULL WHERE id = ?', (pid,))
        cx.commit()
        return {}, f'<b>{kw.get("categoria", "x")}</b> · corregido'

    monkeypatch.setattr(bot, 'aplicar_respuesta', aplicar)
    api._cache.clear()

    srv = ThreadingHTTPServer(('127.0.0.1', 0), api.Manejador)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{srv.server_address[1]}'
    yield alm, juan, otra, base, respuestas
    srv.shutdown()
    cx.close()


def _pedir(base, ruta, token=TOKEN, cuerpo=None):
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    req = urllib.request.Request(base + ruta, data=datos)
    if token:
        req.add_header('Authorization', f'Bearer {token}')
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as ex:
        return ex.code, json.loads(ex.read())


class TestElToken:
    def test_salud_y_pagina_no_lo_piden(self, mundo):
        *_, base, _r = mundo
        assert _pedir(base, '/salud', token=None) == (200, {'ok': True})
        with urllib.request.urlopen(base + '/') as r:
            assert b'Por clasificar' in r.read()

    def test_sin_token_o_con_otro_no_entra(self, mundo):
        *_, base, _r = mundo
        assert _pedir(base, '/pendientes.json', token=None)[0] == 401
        assert _pedir(base, '/pendientes.json', token='otro')[0] == 401

    def test_en_la_url_tambien_sirve(self, mundo):
        *_, base, _r = mundo
        assert _pedir(base, f'/pendientes.json?t={TOKEN}', token=None)[0] == 200

    def test_sin_api_token_el_hilo_no_arranca(self, monkeypatch):
        monkeypatch.delenv('API_TOKEN', raising=False)
        monkeypatch.setattr(api.config, '_ARCHIVO', {})
        parar = threading.Event()
        api.servir(parar)  # vuelve enseguida en vez de quedarse escuchando


class TestClasificar:
    def test_lista_solo_lo_de_juan_con_opciones(self, mundo):
        alm, juan, otra, base, _r = mundo
        mio = _pendiente(alm, juan, 'a')
        _pendiente(alm, otra, 'b')
        _pendiente(alm, juan, 'c', tipo='compra_tcred')  # esa no se pregunta
        codigo, r = _pedir(base, '/pendientes.json')
        assert codigo == 200
        assert [p['id'] for p in r['pendientes']] == [mio]
        assert r['pendientes'][0]['opciones'][:2] == ['Mercado', 'Arriendo']
        # quedan guardadas: el indice de Telegram y el nombre de aqui casan
        assert Almacen(alm.cx).sugerencias(mio)[:2] == ['Mercado', 'Arriendo']

    def test_responder_pasa_por_aplicar_respuesta(self, mundo):
        alm, juan, _otra, base, respuestas = mundo
        pid = _pendiente(alm, juan, 'a')
        codigo, r = _pedir(base, f'/pendientes/{pid}', cuerpo={'categoria': 'Mercado'})
        assert (codigo, r['detalle']) == (200, 'Mercado · corregido')
        assert respuestas == [(pid, {'categoria': 'Mercado', 'aprender': True})]
        # y ya no sale en la lista
        assert _pedir(base, '/pendientes.json')[1]['pendientes'] == []

    def test_descartar(self, mundo):
        alm, juan, _otra, base, respuestas = mundo
        pid = _pendiente(alm, juan, 'a')
        assert _pedir(base, f'/pendientes/{pid}', cuerpo={'descartar': True})[0] == 200
        assert respuestas == [(pid, {'descartar': True})]

    def test_categoria_inventada_no(self, mundo):
        alm, juan, _otra, base, respuestas = mundo
        pid = _pendiente(alm, juan, 'a')
        codigo, _ = _pedir(base, f'/pendientes/{pid}', cuerpo={'categoria': 'Yates'})
        assert codigo == 400
        assert respuestas == []

    def test_lo_de_otra_persona_no_se_toca(self, mundo):
        alm, _juan, otra, base, respuestas = mundo
        pid = _pendiente(alm, otra, 'b')
        codigo, _ = _pedir(base, f'/pendientes/{pid}', cuerpo={'categoria': 'Mercado'})
        assert codigo == 404
        assert respuestas == []

    def test_dos_veces_la_segunda_avisa(self, mundo):
        alm, juan, _otra, base, _r = mundo
        pid = _pendiente(alm, juan, 'a')
        _pedir(base, f'/pendientes/{pid}', cuerpo={'categoria': 'Mercado'})
        assert (
            _pedir(base, f'/pendientes/{pid}', cuerpo={'categoria': 'Mercado'})[0]
            == 409
        )


class TestResumen:
    def test_los_numeros_de_mes_y_lo_pendiente(self, mundo, monkeypatch):
        alm, juan, _otra, base, _r = mundo
        _pendiente(alm, juan, 'a')
        _pendiente(alm, juan, 'b')
        columnas = api.tablero_pg.TABLAS['finanzas.mes_resumen']
        fila = tuple(range(len(columnas)))
        monkeypatch.setattr(api._mes, 'leer', lambda *a, **k: object())
        monkeypatch.setattr(
            api.tablero_pg, 'filas', lambda *a: {'finanzas.mes_resumen': [fila]}
        )
        monkeypatch.setattr(
            api._mes,
            'para_celular',
            lambda _x: {
                'vivir': {'meta': 900_000, 'libre': 1},
                'eliges': date(2027, 1, 16),
            },
        )
        codigo, r = _pedir(base, '/resumen.json')
        assert codigo == 200
        assert r['vivir']['meta'] == 900_000 and r['eliges'] == '2027-01-16'
        assert r['saldo'] == columnas.index('saldo')
        assert (r['pendientes'], r['pendientes_texto']) == (2, '2 por clasificar')

    def test_firefly_caido_es_502_no_500(self, mundo, monkeypatch):
        *_, base, _r = mundo

        def caido(*_a, **_k):
            raise firefly.ApiError(0, 'caido')

        monkeypatch.setattr(api._mes, 'leer', caido)
        assert _pedir(base, '/resumen.json')[0] == 502


def test_json_de_fechas_y_decimales():
    assert json.loads(
        json.dumps({'a': Decimal('1.5'), 'b': date(2026, 12, 1)}, default=api._json)
    ) == {'a': 1.5, 'b': '2026-12-01'}
