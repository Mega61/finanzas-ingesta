"""Cliente de la API de Firefly III.

Version autocontenida de reconciliacion/api/_firefly.py: lee la configuracion
de config.py en vez de un archivo dos niveles arriba, para que el contenedor
funcione sin depender de nada de afuera de automatizacion/.

Nunca imprime el token.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from finanzas import config
from finanzas.dominio import fechas

# Si Firefly esta detras de Cloudflare, el user-agent por defecto de urllib es
# rechazado (error 1010). Hablandole por la red interna de Docker esto no hace
# falta, pero no estorba.
UA = config.get('FIREFLY_UA') or (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36'
)

TIMEOUT = int(config.get('FIREFLY_TIMEOUT', '60'))


class ApiError(Exception):
    def __init__(self, status: int, body: str):
        self.status, self.body = status, body
        super().__init__(f'HTTP {status}: {body[:600]}')


@dataclass(frozen=True)
class Conexion:
    """A que Firefly hablarle y con que token. Una por libro.

    Hasta aqui habia UNA, implicita: la del .env. Con dos personas en la misma
    instancia de Firefly, cada una con su usuario y su token, hablarle al
    Firefly equivocado es publicar en la contabilidad de otro.
    """

    url: str
    # repr=False: el token no sale ni en un traceback ni en un log.
    token: str = field(default='', repr=False)


def del_entorno() -> Conexion:
    """La conexion de siempre: FIREFLY_URL y FIREFLY_TOKEN del entorno."""
    url, tok = config.requerir('FIREFLY_URL', 'FIREFLY_TOKEN')
    return Conexion(url.rstrip('/'), tok)


# El Firefly de la persona que se esta atendiendo. El bot lo fija al recibir
# cada mensaje (`with firefly.usar(...)`), y todo lo que corre adentro -- los
# ultimos movimientos, una edicion, las categorias -- le habla a ESE Firefly
# sin que cada funcion tenga que recibirlo. Es por hilo y por contexto: el hilo
# de la ingesta no ve el del bot.
#
# Sin nada fijado se usa el del entorno, que es el de Juan: asi funcionaba todo
# antes, y asi sigue funcionando para el.
_EN_CURSO: ContextVar[Conexion | None] = ContextVar('firefly_en_curso', default=None)

# Para una persona que no tiene Firefly. Fijarlo hace que cualquier llamada
# falle, en vez de caer al Firefly del entorno, que es de otra persona.
SIN_FIREFLY = Conexion('', '')


@contextlib.contextmanager
def usar(conexion: Conexion) -> Iterator[Conexion]:
    """Todo lo de adentro le habla a ese Firefly."""
    marca = _EN_CURSO.set(conexion)
    try:
        yield conexion
    finally:
        _EN_CURSO.reset(marca)


def en_curso() -> Conexion:
    """La conexion que usa una llamada que no recibio ninguna."""
    c = _EN_CURSO.get()
    if c is SIN_FIREFLY:
        raise ApiError(0, 'esta persona no tiene un libro de Firefly')
    return c or del_entorno()


def llave_en_curso() -> str:
    """Una llave estable del Firefly en curso, para los caches.

    Un cache por ruta ('/api/v1/categories') le mostraba a una persona las
    categorias del Firefly de otra. El token entra hasheado: la llave puede
    terminar en un log.
    """
    c = en_curso()
    return f'{c.url}#{hashlib.sha256(c.token.encode()).hexdigest()[:12]}'


def _base(conexion: Conexion | None = None) -> str:
    return (conexion or en_curso()).url.rstrip('/')


def call(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    conexion: Conexion | None = None,
) -> dict[str, Any]:
    conexion = conexion or en_curso()
    url = _base(conexion) + path
    datos = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(url, data=datos, method=method)
    req.add_header('Authorization', 'Bearer ' + conexion.token)
    req.add_header('Accept', 'application/json')
    req.add_header('User-Agent', UA)
    if datos:
        req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            crudo = r.read().decode('utf-8')
            return json.loads(crudo) if crudo.strip() else {}
    except urllib.error.HTTPError as ex:
        raise ApiError(ex.code, ex.read().decode('utf-8', 'replace')) from None
    except urllib.error.URLError as ex:
        raise ApiError(0, f'no pude conectarme a {conexion.url}: {ex.reason}') from None


def get_all(path: str, conexion: Conexion | None = None) -> list[dict[str, Any]]:
    """GET paginado -> lista de objetos data[]."""
    salida, pagina = [], 1
    while True:
        sep = '&' if '?' in path else '?'
        r = call('GET', f'{path}{sep}page={pagina}&limit=100', conexion=conexion)
        salida.extend(r.get('data', []))
        pg = r.get('meta', {}).get('pagination', {})
        if pagina >= pg.get('total_pages', 1):
            return salida
        pagina += 1


def whoami(conexion: Conexion | None = None) -> str:
    a = call('GET', '/api/v1/about', conexion=conexion)['data']
    return f'Firefly III v{a.get("version")} · API {a.get("api_version")} · {_base(conexion)}'


def accounts_index(conexion: Conexion | None = None) -> dict[str, dict[str, Any]]:
    """{nombre: {'id','type','active'}}. Si un nombre existe en varios tipos gana
    asset y luego liabilities: son los unicos que hay que referenciar por id."""
    PRIO = {'asset': 0, 'liabilities': 1}
    idx = {}
    for a in get_all('/api/v1/accounts', conexion=conexion):
        at = a['attributes']
        n = at['name']
        cur = idx.get(n)
        if cur is None or PRIO.get(at['type'], 9) < PRIO.get(cur['type'], 9):
            idx[n] = {
                'id': a['id'],
                'type': at['type'],
                'active': at.get('active', True),
            }
    return idx


def budgets_index(conexion: Conexion | None = None) -> dict[str, str]:
    return {
        b['attributes']['name']: b['id']
        for b in get_all('/api/v1/budgets', conexion=conexion)
    }


def buscar_por_external_id(
    external_id: str, conexion: Conexion | None = None
) -> str | None:
    """La red de idempotencia: si esta transaccion ya se publico, devuelve su id.

    Firefly guarda external_id por transaction_journal. Se consulta antes de
    crear para que un reintento no duplique.
    """
    q = urllib.parse.quote(f'external_id:"{external_id}"')
    try:
        r = call(
            'GET', f'/api/v1/search/transactions?query={q}&limit=5', conexion=conexion
        )
    except ApiError:
        return None
    for t in r.get('data', []):
        for split in t.get('attributes', {}).get('transactions', []):
            if split.get('external_id') == external_id:
                return t['id']
    return None


# ------------------------------------------------- edicion de transacciones
# Se usan en la conciliacion: confirmar quita la etiqueta, corregir cambia el
# monto. Firefly exige mandar el transaction_journal_id de cada split.


def _splits(tx_id: str, conexion: Conexion | None = None) -> list[dict[str, Any]]:
    t = call('GET', f'/api/v1/transactions/{tx_id}', conexion=conexion)
    return t['data']['attributes']['transactions']


def quitar_etiqueta(
    tx_id: str, etiqueta: str, conexion: Conexion | None = None
) -> bool:
    """Saca una etiqueta de todos los splits. Devuelve True si cambio algo."""
    nuevos, cambio = [], False
    for s in _splits(tx_id, conexion=conexion):
        tags = list(s.get('tags') or [])
        if etiqueta in tags:
            tags = [x for x in tags if x != etiqueta]
            cambio = True
        nuevos.append(
            {'transaction_journal_id': s.get('transaction_journal_id'), 'tags': tags}
        )
    if not cambio:
        return False
    call(
        'PUT',
        f'/api/v1/transactions/{tx_id}',
        {'transactions': nuevos},
        conexion=conexion,
    )
    return True


def agregar_etiqueta(
    tx_id: str, *etiquetas: str, conexion: Conexion | None = None
) -> list[str]:
    """Agrega etiquetas SIN borrar las que ya estan. Devuelve la lista final.

    La API reemplaza `tags` completo, asi que hay que leer, unir y escribir. Si
    se mandara solo la nueva se perderian `sin-confirmar` e
    `ingesta-automatica`, que son las que usa la conciliacion para saber que
    falta cruzar contra el extracto.
    """
    nuevos = [e.strip() for e in etiquetas if e and e.strip()]
    if not nuevos:
        return []
    cambios, final = [], []
    for s in _splits(tx_id, conexion=conexion):
        tags = list(s.get('tags') or [])
        bajas = {t.lower() for t in tags}
        for e in nuevos:
            if e.lower() not in bajas:
                tags.append(e)
                bajas.add(e.lower())
        final = tags
        cambios.append(
            {'transaction_journal_id': s.get('transaction_journal_id'), 'tags': tags}
        )
    call(
        'PUT',
        f'/api/v1/transactions/{tx_id}',
        {'transactions': cambios},
        conexion=conexion,
    )
    return final


def cambiar_monto(
    tx_id: str,
    monto: float,
    nota_extra: str | None = None,
    conexion: Conexion | None = None,
) -> bool:
    """Corrige el monto cuando el extracto trae otro. Solo para transacciones
    de un solo split: si hay varios no se toca, se avisa."""
    ss = _splits(tx_id, conexion=conexion)
    if len(ss) != 1:
        raise ApiError(0, f'la transaccion {tx_id} tiene {len(ss)} splits, no la toco')
    s = ss[0]
    cambio = {
        'transaction_journal_id': s.get('transaction_journal_id'),
        'amount': f'{abs(float(monto)):.2f}',
    }
    if nota_extra:
        cambio['notes'] = ((s.get('notes') or '') + '\n' + nota_extra).strip()[:4000]
    call(
        'PUT',
        f'/api/v1/transactions/{tx_id}',
        {'transactions': [cambio]},
        conexion=conexion,
    )
    return True


def borrar(tx_id: str, conexion: Conexion | None = None) -> bool:
    call('DELETE', f'/api/v1/transactions/{tx_id}', conexion=conexion)
    return True


def actualizar_split(
    tx_id: str, conexion: Conexion | None = None, **campos: Any
) -> bool:
    """Cambia campos de una transaccion de un solo split.

    Campos utiles: category_name, budget_name, destination_name,
    source_name, description, tags, notes.
    """
    ss = _splits(tx_id, conexion=conexion)
    if len(ss) != 1:
        raise ApiError(0, f'la transaccion {tx_id} tiene {len(ss)} splits, no la toco')
    cambio = {'transaction_journal_id': ss[0].get('transaction_journal_id')}
    cambio.update(campos)
    call(
        'PUT',
        f'/api/v1/transactions/{tx_id}',
        {'transactions': [cambio]},
        conexion=conexion,
    )
    return True


# ------------------------------------------------- alcancias y facturas fijas
#
# El plan de caja vive en el bot, pero lo que se puede ver en Firefly se ve
# alla: la meta del fondo como alcancia (piggy bank) y los compromisos de cada
# mes como facturas (bills). Firefly 6.2 en adelante: una alcancia tiene una
# lista de cuentas, cada una con su `current_amount`.


def saldo_de(atributos: dict[str, Any]) -> float:
    """El saldo real de una cuenta: lo que hay, o en negativo lo que se debe.

    Desde Firefly 6.7 `current_balance` trae sumado el saldo virtual, que en
    las tarjetas es el cupo: una VISA de 60M con 5,98M de deuda salia en
    +54,02M y el bot creia que no habia nada que pagar. Una cuenta sin ningun
    movimiento sale en 0, sin el cupo: esa no se toca.
    """
    saldo = float(atributos.get('current_balance') or 0)
    if not saldo:
        return 0.0
    return round(saldo - float(atributos.get('virtual_balance') or 0), 2)


def saldo_al(cuenta_id: str, dia: str, conexion: Conexion | None = None) -> float:
    """El saldo de una cuenta al final de ese dia ('YYYY-MM-DD'). Es como se
    sabe cuanto debia una tarjeta el dia del corte: lo del extracto."""
    a = call('GET', f'/api/v1/accounts/{cuenta_id}?date={dia}', conexion=conexion)
    return saldo_de(a['data']['attributes'])


def alcancias(conexion: Conexion | None = None) -> list[dict[str, Any]]:
    return get_all('/api/v1/piggy-banks', conexion=conexion)


def guardar_alcancia(
    nombre: str,
    objetivo: float,
    cuenta_id: str,
    actual: float,
    alcancia_id: str | None = None,
    notas: str | None = None,
    moneda: str = 'COP',
    conexion: Conexion | None = None,
) -> str:
    """Crea la alcancia, o la actualiza si viene `alcancia_id`. Devuelve su id."""
    # Firefly 6.6 exige la moneda al crear: sin ella responde 422.
    cuerpo: dict[str, Any] = {
        'name': nombre,
        'target_amount': f'{objetivo:.2f}',
        'transaction_currency_code': moneda,
        'accounts': [{'account_id': str(cuenta_id), 'current_amount': f'{actual:.2f}'}],
    }
    if notas is not None:
        cuerpo['notes'] = notas
    if alcancia_id:
        r = call('PUT', f'/api/v1/piggy-banks/{alcancia_id}', cuerpo, conexion=conexion)
    else:
        cuerpo['start_date'] = fechas.hoy().isoformat()
        r = call('POST', '/api/v1/piggy-banks', cuerpo, conexion=conexion)
    return str(r['data']['id'])


def facturas_fijas(conexion: Conexion | None = None) -> list[dict[str, Any]]:
    return get_all('/api/v1/bills', conexion=conexion)


def guardar_factura_fija(
    nombre: str,
    monto: float,
    desde: date,
    activa: bool = True,
    factura_id: str | None = None,
    notas: str | None = None,
    moneda: str = 'COP',
    conexion: Conexion | None = None,
) -> str:
    """Una factura mensual (bill). Crea, o actualiza si viene `factura_id`."""
    cuerpo: dict[str, Any] = {
        'name': nombre,
        'currency_code': moneda,
        'amount_min': f'{monto:.2f}',
        'amount_max': f'{monto:.2f}',
        'date': desde.isoformat(),
        'repeat_freq': 'monthly',
        'skip': 0,
        'active': activa,
    }
    if notas is not None:
        cuerpo['notes'] = notas
    if factura_id:
        r = call('PUT', f'/api/v1/bills/{factura_id}', cuerpo, conexion=conexion)
    else:
        r = call('POST', '/api/v1/bills', cuerpo, conexion=conexion)
    return str(r['data']['id'])


def destinos_recurrentes(conexion: Conexion | None = None) -> dict[str, float]:
    """Cuenta -> monto del recibo que Firefly ya crea solo cada mes.

    Son los programados: Tigo, el arriendo, el gimnasio, las cuotas de manejo,
    Amazon Prime. Firefly los crea por su cuenta, asi que si la ingesta publica
    ADEMAS el cargo que llega por la alerta del banco, el recibo queda contado
    dos veces.

    El anti-duplicado por monto no los agarra: el programado lleva el monto de
    siempre (119.900 de Tigo) y el cargo real trae el del mes (129.721), que
    nunca se parecen lo suficiente para chocar.

    Va el MONTO y no solo el nombre porque una cuenta puede recibir cosas que
    no son el recibo: a 'Bancolombia' le entran las cuotas de manejo de tres
    tarjetas y tambien cualquier traslado. Tapar todo lo que le llegue seria
    peor que el duplicado.
    """
    salida: dict[str, float] = {}
    for r in get_all('/api/v1/recurrences', conexion=conexion):
        a = r.get('attributes', {})
        if not a.get('active', True):
            continue
        for t in a.get('transactions', []) or []:
            nombre = t.get('destination_name')
            if not nombre:
                continue
            try:
                salida[nombre] = float(t.get('amount') or 0)
            except (TypeError, ValueError):
                continue
    return salida


# ------------------------------------------------------------------ cliente


class Cliente:
    """Un Firefly concreto: el del libro de una persona.

    Tiene los mismos nombres que las funciones del modulo, asi que donde antes
    se usaba el modulo (`firefly.get_all(...)`) sirve un cliente
    (`cliente.get_all(...)`). Delega en esas funciones y no las repite: lo que
    se arregle ahi vale para los dos, y las pruebas que reemplazan
    `firefly.call` siguen interceptando todo.
    """

    def __init__(self, conexion: Conexion):
        self.conexion = conexion

    def __repr__(self) -> str:
        return f'Cliente({self.conexion!r})'

    def call(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return call(method, path, payload, conexion=self.conexion)

    def get_all(self, path: str) -> list[dict[str, Any]]:
        return get_all(path, conexion=self.conexion)

    def whoami(self) -> str:
        return whoami(conexion=self.conexion)

    def accounts_index(self) -> dict[str, dict[str, Any]]:
        return accounts_index(conexion=self.conexion)

    def budgets_index(self) -> dict[str, str]:
        return budgets_index(conexion=self.conexion)

    def buscar_por_external_id(self, external_id: str) -> str | None:
        return buscar_por_external_id(external_id, conexion=self.conexion)

    def quitar_etiqueta(self, tx_id: str, etiqueta: str) -> bool:
        return quitar_etiqueta(tx_id, etiqueta, conexion=self.conexion)

    def agregar_etiqueta(self, tx_id: str, *etiquetas: str) -> list[str]:
        return agregar_etiqueta(tx_id, *etiquetas, conexion=self.conexion)

    def cambiar_monto(
        self, tx_id: str, monto: float, nota_extra: str | None = None
    ) -> bool:
        return cambiar_monto(tx_id, monto, nota_extra, conexion=self.conexion)

    def borrar(self, tx_id: str) -> bool:
        return borrar(tx_id, conexion=self.conexion)

    def actualizar_split(self, tx_id: str, **campos: Any) -> bool:
        return actualizar_split(tx_id, conexion=self.conexion, **campos)

    def destinos_recurrentes(self) -> dict[str, float]:
        return destinos_recurrentes(conexion=self.conexion)

    def asegurar_cuenta_de_activo(self, nombre: str) -> str:
        """La cuenta de activo con ese nombre; la crea si no esta. Es la de los
        prestamos: su saldo es lo que le deben a la persona."""
        ya = self.accounts_index().get(nombre)
        if ya and ya['type'] == 'asset':
            return ya['id']
        r = self.call(
            'POST',
            '/api/v1/accounts',
            {
                'name': nombre,
                'type': 'asset',
                'account_role': 'defaultAsset',
                'currency_code': 'COP',
                'include_net_worth': True,
                'notes': 'Prestamos entre personas. Saldo positivo: te deben.',
            },
        )
        return str((r.get('data') or {}).get('id'))
