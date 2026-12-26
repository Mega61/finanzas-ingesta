"""Los avisos que le llegan a Juan sin pedirlos. Son los unicos.

Antes le llegaban el /hoy a las 8, el tablero a las 21, una pregunta por cada
movimiento y otra por cada producto del super. Ahora (ver aplicacion/mes.py):

  dia 2       paga la VISA, el total
  dia 10      el saldo de la Rappicard
  dia 15      la quincena: que pagar
  dia 16      cuanto pasar a Nu y que cosa grande elegir
  domingo     la semana y los dos bolsillos
  y una alerta cuando un presupuesto cruza el 80% o el 100% de lo libre de
  verdad, una vez por presupuesto y por mes. Y otra cuando van dos compras
  grandes en diez dias, y otra si el mercado pasa de 600 mil en la quincena.

El servicio llama `de_juan` en cada vuelta (cada 15 minutos). Cada aviso
queda anotado en `avisos_enviados`, asi que un reinicio no lo repite. De noche
(22 a 7) no sale nada.

Los chats de las demas personas no pasan por aqui: lo de Mariana sigue igual.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta

from finanzas import registro
from finanzas.adaptadores import firefly, postgres, telegram
from finanzas.adaptadores.almacen import Almacen
from finanzas.aplicacion import compras, libros, tablero_pg
from finanzas.aplicacion import mes as _mes
from finanzas.aplicacion import sobres as _sobres
from finanzas.dominio import fechas
from finanzas.entrada import bot

# Las alertas de presupuesto leen Firefly entero (presupuestos, cuentas fijas,
# gastos del mes): una vez por hora basta, no cada 15 minutos.
MINUTOS_ENTRE_ALERTAS = 60
_ultima_revision: dict[int, float] = {}


def juan(alm: Almacen):
    """El usuario de Juan con chat, o None."""
    return next(
        (u for u in alm.usuarios() if u['nombre'] == 'Juan' and u['telegram_chat_id']),
        None,
    )


def de_juan(cx, ahora: datetime | None = None) -> list[str]:
    """Manda lo que toque ahora. Devuelve las claves de lo que mando."""
    if not bot.juan_en_calma():
        return []
    alm = Almacen(cx)
    u = juan(alm)
    if u is None:
        return []
    ahora = ahora or fechas.ahora()
    if bot._es_de_noche(ahora.hour):
        return []
    with firefly.usar(libros.conexion_firefly_de(alm, u['id'])):
        mandados = _recordatorios(cx, alm, u, ahora)
        mandados += _alertas(cx, alm, u, ahora)
    return mandados


def _recordatorios(cx, alm: Almacen, u, ahora: datetime) -> list[str]:
    hoy, uid, chat = ahora.date(), u['id'], u['telegram_chat_id']
    m = _mes.modelo((_mes._vigente(alm, uid) or {}).get('mes'))
    claves = _mes.recordatorios(m, hoy, ahora.hour)
    # La nomina se busca solo el dia de la quincena, antes de la hora de
    # siempre y si el aviso no ha salido: es una consulta a Firefly.
    if (
        'quincena' not in claves
        and not alm.aviso_enviado(uid, f'quincena:{hoy}')
        and 'quincena' in _mes.recordatorios(m, hoy, 23)
    ):
        try:
            if _mes.llego_nomina(m, hoy):
                claves = _mes.recordatorios(m, hoy, ahora.hour, llego_nomina=True)
        except firefly.ApiError as ex:
            registro.aviso(f'avisos: {ex}')
    faltan = [k for k in claves if not alm.aviso_enviado(uid, f'{k}:{hoy}')]
    if not faltan:
        return []
    x = _mes.leer(alm, uid, hoy, cx=cx)
    mandados = []
    for k in faltan:
        texto = _texto(cx, x, k, uid)
        if texto:
            telegram.enviar(chat, texto)
            mandados.append(k)
        # Se anota aunque no haya salido nada (la VISA ya estaba pagada): asi
        # no se vuelve a leer Firefly cada 15 minutos para decidir lo mismo.
        alm.marcar_aviso(uid, f'{k}:{hoy}')
    return mandados


def _texto(cx, x: _mes.Mes, clave: str, uid: int) -> str | None:
    if clave.startswith('tarjeta:'):
        return _mes.texto_tarjeta(x, clave.split(':', 1)[1])
    if clave == 'quincena':
        return _mes.texto_quincena(x)
    if clave == 'eleccion':
        try:
            ideas = compras.ideas_de_firefly(excluir=(x.modelo.fondo,))
        except firefly.ApiError:
            ideas = []
        return _mes.texto_eleccion(x, ideas)
    if clave == 'domingo':
        return _mes.texto_domingo(x, bot.sin_identificar(cx, uid))
    return None


def _alertas(cx, alm: Almacen, u, ahora: datetime) -> list[str]:
    uid = u['id']
    ahora_s = time.monotonic()
    if ahora_s - _ultima_revision.get(uid, -1e9) < MINUTOS_ENTRE_ALERTAS * 60:
        return []
    _ultima_revision[uid] = ahora_s
    try:
        m, d = _mes.disponible_de(alm, uid, ahora.date(), cx=cx)
    except firefly.ApiError as ex:
        registro.aviso(f'alertas: {ex}')
        return []
    mes_ = f'{ahora.year:04d}-{ahora.month:02d}'
    ya = alm.avisos_con_prefijo(uid, f'bolsillo:{mes_}:') | alm.avisos_con_prefijo(
        uid, f'sin_cubrir:{mes_}'
    )
    mandados = []
    for nombre, umbral, claves in _mes.alertas(m, d, ya):
        telegram.enviar(u['telegram_chat_id'], _mes.texto_alerta(d, nombre, umbral))
        for k in claves:
            alm.marcar_aviso(uid, k)
        mandados.append(claves[-1])
    hoy = ahora.date()
    return mandados + _racha(alm, u, hoy) + _mercado(alm, u, hoy)


def _racha(alm: Almacen, u, hoy) -> list[str]:
    """Dos compras grandes en diez dias. Una vez por racha, no por compra."""
    desde = hoy - timedelta(days=_mes.DIAS_RACHA - 1)
    if any(
        k.split(':', 1)[1] >= str(desde)
        for k in alm.avisos_con_prefijo(u['id'], 'racha:')
    ):
        return []
    try:
        grandes = _mes.racha(_mes._movimientos(desde, hoy), hoy)
    except firefly.ApiError as ex:
        registro.aviso(f'racha: {ex}')
        return []
    if not grandes:
        return []
    clave = f'racha:{hoy}'
    telegram.enviar(u['telegram_chat_id'], _mes.texto_racha(grandes, hoy))
    alm.marcar_aviso(u['id'], clave)
    return [clave]


def _mercado(alm: Almacen, u, hoy) -> list[str]:
    """El mercado paso el tope de la quincena. Una vez por quincena."""
    desde = _sobres.quincena(hoy)[0]
    clave = f'mercado:{desde}'
    if alm.aviso_enviado(u['id'], clave):
        return []
    try:
        van = _mes.mercado_pasado(_mes._movimientos(desde, hoy), hoy)
    except firefly.ApiError as ex:
        registro.aviso(f'mercado: {ex}')
        return []
    if van is None:
        return []
    telegram.enviar(u['telegram_chat_id'], _mes.texto_mercado_pasado(van, hoy))
    alm.marcar_aviso(u['id'], clave)
    return [clave]


def tablero(cx, ahora: datetime | None = None) -> dict:
    """El mes de Juan y sus sobres de mercado, a Postgres para Metabase.

    Los mismos numeros de /mes, leidos con la conexion de Juan. Sin
    POSTGRES_DSN no hace nada."""
    if not postgres.disponible():
        return {}
    alm = Almacen(cx)
    u = juan(alm)
    if u is None:
        return {}
    ahora = ahora or fechas.ahora()
    with firefly.usar(libros.conexion_firefly_de(alm, u['id'])):
        x = _mes.leer(alm, u['id'], ahora.date(), cx=cx)
    try:
        s = _sobres.leer(cx, ahora.date())
    except Exception:
        s = None  # sin facturas el resto del tablero igual sirve
    return tablero_pg.cargar(x, s, ahora)
