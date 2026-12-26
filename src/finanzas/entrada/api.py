"""La API del celular: el widget de plata y clasificar sin abrir Telegram.

Corre como un tercer hilo de `finanzas servicio`, al lado de la ingesta y el
bot. No sale a internet: el puerto se publica solo en 127.0.0.1 del servidor y
`tailscale serve` lo expone a la tailnet con HTTPS. Aun asi pide token, porque
la tailnet tiene mas aparatos que el celular de Juan.

  GET  /salud                 sin token, para el healthcheck
  GET  /                      la pagina de clasificar (instalable desde Brave)
  GET  /resumen.json          los numeros de /mes + cuantas faltan por clasificar
  GET  /pendientes.json       las transferencias sin identificar, con opciones
  POST /pendientes/<id>       {"categoria": "..."} o {"descartar": true}

El token va en `Authorization: Bearer ...` o en `?t=...`. Lo segundo existe
para abrir la pagina la primera vez desde un link.

Las respuestas pasan por `bot.aplicar_respuesta`, la misma funcion del boton
de Telegram: aprenden la regla y publican o corrigen en Firefly igual.
"""

from __future__ import annotations

import hmac
import json
import re
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from finanzas import config, registro
from finanzas.adaptadores import db, firefly
from finanzas.adaptadores.almacen import Almacen
from finanzas.aplicacion import libros, tablero_pg
from finanzas.aplicacion import mes as _mes
from finanzas.dominio import fechas
from finanzas.entrada import avisos, bot
from finanzas.entrada.pagina import PAGINA

PUERTO = 8787
# /mes le pega a Firefly varias veces. El widget refresca cada media hora y la
# pagina al abrir; cinco minutos de cache sobran.
CACHE_RESUMEN_S = 300
MAX_PENDIENTES = 20

_cache: dict[str, tuple[float, dict]] = {}
_candado = threading.Lock()


def log(mensaje: str) -> None:
    registro.log('api', mensaje)


def _json(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    raise TypeError(type(v).__name__)


def _sin_html(texto: str) -> str:
    return re.sub(r'<[^>]+>', '', texto or '').strip()


class _Juan:
    """Conexion propia + el usuario de Juan + su Firefly, por peticion.

    sqlite no comparte conexiones entre hilos y ThreadingHTTPServer atiende
    cada peticion en uno nuevo."""

    def __enter__(self):
        self.cx = db.conectar()
        self.alm = Almacen(self.cx)
        self.u = avisos.juan(self.alm)
        if self.u is None:
            self.cx.close()
            raise LookupError('no hay usuario Juan con chat')
        self._ff = firefly.usar(libros.conexion_firefly_de(self.alm, self.u['id']))
        self._ff.__enter__()
        return self

    def __exit__(self, *exc):
        try:
            self._ff.__exit__(*exc)
        finally:
            self.cx.close()


def resumen(j: _Juan) -> dict:
    with _candado:
        hit = _cache.get('resumen')
        if hit and time.monotonic() - hit[0] < CACHE_RESUMEN_S:
            datos = dict(hit[1])
        else:
            x = _mes.leer(j.alm, j.u['id'], cx=j.cx)
            fila = tablero_pg.filas(x, None, fechas.ahora())['finanzas.mes_resumen'][0]
            datos = dict(
                zip(tablero_pg.TABLAS['finanzas.mes_resumen'], fila, strict=True)
            )
            datos |= _mes.para_celular(x)
            _cache['resumen'] = (time.monotonic(), dict(datos))
    # Lo pendiente no se cachea: acabas de clasificar y el widget tiene que
    # bajar a cero ya, no en cinco minutos.
    filas = bot.sin_identificar(j.cx, j.u['id'], MAX_PENDIENTES)
    datos['pendientes'] = len(filas)
    datos['pendientes_texto'] = (
        'todo clasificado'
        if not filas
        else f'{len(filas)} por clasificar'
        if len(filas) > 1
        else '1 por clasificar'
    )
    return datos


def _opciones(j: _Juan, p) -> list[str]:
    """Las mismas opciones que tendrian los botones de Telegram, guardadas
    para que una respuesta por posicion o por nombre siempre case."""
    sug = j.alm.sugerencias(p['id'])
    if not sug:
        sug = bot.sugerir_categorias(j.cx, j.u['id'], p)
        if sug:
            j.alm.guardar_sugerencias(p['id'], sug)
    return sug


def pendientes(j: _Juan) -> dict:
    filas = bot.sin_identificar(j.cx, j.u['id'], MAX_PENDIENTES)
    return {
        'pendientes': [
            {
                'id': p['id'],
                'fecha': p['fecha'],
                'hora': p['hora'],
                'valor': float(p['valor']),
                'tipo': p['tipo'],
                'contraparte': p['contraparte'],
                'descripcion': p['descripcion'],
                'opciones': _opciones(j, p),
            }
            for p in filas
        ],
        'categorias': bot._categorias_firefly(),
    }


def responder(j: _Juan, pid: int, cuerpo: dict) -> tuple[int, dict]:
    p = j.alm.pendiente(pid)
    if p is None or p['usuario_id'] != j.u['id']:
        return 404, {'error': 'ese movimiento no existe'}
    if p['pregunta'] is None:
        return 409, {'error': 'ese movimiento ya estaba clasificado'}

    if cuerpo.get('descartar'):
        _, detalle = bot.aplicar_respuesta(j.cx, pid, descartar=True)
        log(f'#{pid} descartado')
        return 200, {'ok': True, 'detalle': _sin_html(detalle)}

    cat = (cuerpo.get('categoria') or '').strip()
    validas = set(_opciones(j, p)) | set(bot._categorias_firefly())
    if not cat or cat not in validas:
        return 400, {'error': f'categoria desconocida: {cat!r}'}
    _, detalle = bot.aplicar_respuesta(
        j.cx, pid, categoria=cat, aprender=cuerpo.get('aprender', True) is not False
    )
    log(f'#{pid} → {cat}')
    return 200, {'ok': True, 'detalle': _sin_html(detalle)}


class Manejador(BaseHTTPRequestHandler):
    server_version = 'finanzas-api'

    def log_message(self, formato, *args):  # el log de http.server es ruido
        pass

    def _mandar(self, codigo: int, cuerpo, tipo='application/json') -> None:
        datos = (
            cuerpo.encode()
            if isinstance(cuerpo, str)
            else json.dumps(cuerpo, default=_json, ensure_ascii=False).encode()
        )
        self.send_response(codigo)
        self.send_header('Content-Type', f'{tipo}; charset=utf-8')
        self.send_header('Content-Length', str(len(datos)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(datos)

    def _autorizado(self, url) -> bool:
        token = config.get('API_TOKEN') or ''
        dado = self.headers.get('Authorization', '').removeprefix('Bearer ').strip()
        dado = dado or (parse_qs(url.query).get('t') or [''])[0]
        return bool(token) and hmac.compare_digest(dado.encode(), token.encode())

    def _atender(self, metodo: str) -> None:
        url = urlparse(self.path)
        ruta = url.path.rstrip('/') or '/'
        if metodo == 'GET' and ruta == '/salud':
            return self._mandar(200, {'ok': True})
        if metodo == 'GET' and ruta == '/':
            # La pagina no trae datos: los pide con el token que guarda.
            return self._mandar(200, PAGINA, 'text/html')
        if not self._autorizado(url):
            return self._mandar(401, {'error': 'token'})
        try:
            with _Juan() as j:
                if metodo == 'GET' and ruta == '/resumen.json':
                    return self._mandar(200, resumen(j))
                if metodo == 'GET' and ruta == '/pendientes.json':
                    return self._mandar(200, pendientes(j))
                m = re.fullmatch(r'/pendientes/(\d+)', ruta)
                if metodo == 'POST' and m:
                    largo = int(self.headers.get('Content-Length') or 0)
                    try:
                        cuerpo = json.loads(self.rfile.read(largo) or b'{}')
                    except ValueError:
                        return self._mandar(400, {'error': 'json'})
                    return self._mandar(*responder(j, int(m.group(1)), cuerpo))
                return self._mandar(404, {'error': 'no existe'})
        except firefly.ApiError as ex:
            log(f'firefly: {ex}')
            return self._mandar(502, {'error': 'Firefly no responde'})
        except Exception as ex:
            log(f'{metodo} {ruta}: {ex!r}')
            return self._mandar(500, {'error': 'algo fallo, mira el log'})

    def do_GET(self):
        self._atender('GET')

    def do_POST(self):
        self._atender('POST')


def servir(parar: threading.Event) -> None:
    """El hilo de la API. Sin API_TOKEN no arranca: mejor apagada que abierta."""
    if not config.get('API_TOKEN'):
        log('sin API_TOKEN, la API no arranca')
        return
    srv = ThreadingHTTPServer(('0.0.0.0', PUERTO), Manejador)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name='api-http', daemon=True).start()
    log(f'escuchando en :{PUERTO}')
    parar.wait()
    srv.shutdown()
