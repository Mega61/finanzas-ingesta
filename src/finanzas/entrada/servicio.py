"""El proceso que corre siempre. Es lo que arranca el contenedor.

Junta las dos mitades que antes eran comandos separados:

  hilo de ingesta   cada N minutos: baja correo, parsea, clasifica, publica,
                    y manda por Telegram lo que no supo clasificar
  hilo del bot      long polling de Telegram, atendiendo tus respuestas

Y dos tareas con horario:

  resumen diario    a la hora que digas, te dice que quedo sin conciliar
  conciliacion      una vez al dia, cruza los extractos que hayan llegado

    finanzas servicio                  # corre para siempre
    finanzas servicio --una-vuelta     # una pasada y sale, para probar

Cada hilo abre su propia conexion a SQLite: no se pueden compartir entre
hilos. La base esta en WAL, asi que leer y escribir a la vez no se bloquea.
"""

import argparse
import contextlib
import signal
import sys
import threading
import time
import traceback
from datetime import timedelta

from finanzas import config, registro
from finanzas.adaptadores import db, firefly, telegram
from finanzas.aplicacion import conciliador, libros, plan_firefly, por_factura
from finanzas.aplicacion import plan as plan_caja
from finanzas.dominio import dinero, fechas
from finanzas.entrada import api, avisos, bot, bot_libros, demonio

# Cada cuanto se revisa el correo.
INTERVALO_MIN = int(config.get('INGESTA_INTERVALO_MIN', '15'))
# Hora local del resumen diario. Vacio = no mandar resumen.
HORA_RESUMEN = config.get('RESUMEN_HORA', '21:00')
# Y en la mañana, cuanto se puede gastar hoy. Vacio lo apaga.
HORA_MANANA = config.get('MANANA_HORA', '08:00')
# Hora de la conciliacion contra extractos, una vez al dia.
HORA_CONCILIAR = config.get('CONCILIAR_HORA', '03:30')
# Cada cuanto se sube el dashboard de mercado a Postgres. Mas espaciado que la
# ingesta a proposito: una alerta del banco es urgente, un dashboard no.
EXPORT_INTERVALO_MIN = int(config.get('EXPORT_INTERVALO_MIN', '60'))
# El tablero del mes (Control Financiero) va mas seguido: es plata de hoy, y
# un pago o una compra tiene que verse sin esperar una hora.
TABLERO_INTERVALO_MIN = int(config.get('TABLERO_INTERVALO_MIN', '15'))
# Si la carga escribe de verdad. Arranca en 'no' como INGESTA_EN_SERIO y por
# la misma razon, solo que aqui pesa mas: el esquema `finanzas` vive DENTRO de
# la base de produccion de Firefly. En 'no' igual corre, pero en ensayo: dice
# en el log cuantas filas hay hoy y cuantas entrarian, sin tocar nada.
EXPORT_EN_SERIO = str(config.get('EXPORT_EN_SERIO', 'no')).lower() in (
    '1',
    'si',
    'true',
    'yes',
)
# Si se publica de verdad. Arranca en seco a proposito: hay que decir que si.
EN_SERIO = str(config.get('INGESTA_EN_SERIO', 'no')).lower() in (
    '1',
    'si',
    'sí',
    'yes',
    'true',
)

_parar = threading.Event()


# `registro.log` es el mismo que tenia este archivo, movido a un solo sitio:
# antes servicio ponia marca de tiempo y el resto del codigo usaba print pelado,
# asi que en los logs del contenedor la mitad de las lineas tenia hora.
log = registro.log


def _avisar(texto):
    """Le cuenta al usuario que algo se rompio, si se puede."""
    chat = config.get('TELEGRAM_CHAT_ID_JUAN')
    if not chat:
        return
    with contextlib.suppress(Exception):
        telegram.enviar(chat, texto)


def _sincronizar_plan(cx, u):
    """Una vez al dia, la alcancia del fondo con el saldo de hoy, y las
    facturas fijas como dice el plan. Solo quien tiene plan."""
    try:
        vigente = plan_caja.vigente(db.almacen(cx), u['id'])
        if vigente is None:
            return
        with firefly.usar(libros.conexion_firefly_de(db.almacen(cx), u['id'])):
            h = plan_firefly.sincronizar(vigente[0])
        if h['alcancia']:
            a = h['alcancia']
            log('plan', f'{a["nombre"]}: {a["actual"]:,.0f} de {a["objetivo"]:,.0f}')
    except Exception as ex:
        log('plan', f'ERROR ({u["nombre"]}): {ex}')


def _en_calma(cx):
    """Los usuarios a los que el bot no les escribe por cada cosa: Juan, si
    MODO_JUAN no dice «antes». Lo de las demas personas sigue igual."""
    if not bot.juan_en_calma():
        return set()
    u = avisos.juan(db.almacen(cx))
    return {u['id']} if u else set()


def _contar_por_factura(cx, c, callar=False):
    """Le dice a quien compro que su compra cambio de categoria por la
    factura. Sin botones: si no es, se corrige como cualquier otra. A Juan en
    calma no: queda en el log y en Firefly."""
    plata = dinero.formatear(abs(c['valor']), 'COP')
    log(
        'factura',
        f'#{c["pendiente_id"]} {plata} {c["contraparte"]}: '
        f'{c["antes"]} -> {c["categoria"]} ({c["razon"]})',
    )
    if not EN_SERIO or callar:
        return
    u = next((x for x in db.almacen(cx).usuarios() if x['id'] == c['usuario_id']), None)
    if not u or not u['telegram_chat_id']:
        return
    with contextlib.suppress(Exception):
        telegram.enviar(
            u['telegram_chat_id'],
            f'🧾 Por la factura, lo de <b>{c["contraparte"]}</b> por {plata} '
            f'({c["fecha"]}) era <b>{c["categoria"]}</b>'
            + (f', no {c["antes"]}' if c['antes'] else '')
            + f'.\n<i>{c["razon"]}</i>',
        )


# --------------------------------------------------------------- hilo ingesta


def pasada(cx, uid):
    """Una vuelta completa. Devuelve cuantos movimientos nuevos entraron."""
    nuevos = demonio.paso_bajar(cx)
    if nuevos:
        demonio.paso_procesar(cx, uid)
    conteo = demonio.paso_publicar(cx, en_serio=EN_SERIO) or {}
    # Lo que no se supo clasificar se pregunta de una, menos a Juan: a el le
    # llegan juntas el domingo (ver entrada/avisos.py).
    calma = _en_calma(cx)
    mandadas = bot.preguntar_pendientes(cx, excepto=calma)
    # Las transferencias de clientas que esperaban a la Caja: si ya
    # aparecieron, se enlazan. Va DESPUES de preguntar y aislada: habla con el
    # puente de Actual, y un puente lento o caido tumbaba la pasada entera
    # antes de mandar una sola pregunta, la venta nueva incluida.
    try:
        bot_libros.revisar_ventas_en_espera(cx)
    except Exception as ex:
        log('ventas', f'no pude revisar las que esperan: {ex}')
    # Las facturas de supermercado van despues y con su propio cupo: son
    # menos urgentes que una alerta del banco y no deben taparla.
    demonio.paso_facturas(cx)
    # Con la factura a la mano, la compra que la regla mando a Mercado y era
    # un almuerzo o un mecato se corrige, y se cuenta.
    for c in por_factura.revisar(cx, dry_run=not EN_SERIO):
        _contar_por_factura(cx, c, callar=c['usuario_id'] in calma)
    # Y la de Farmatodo que es de todo un poco no se adivina: se pregunta.
    # Las facturas son de Juan; con el en calma, ni esa ni los productos.
    for m in [] if calma else por_factura.mezclas_por_preguntar(cx):
        if not EN_SERIO:
            continue
        try:
            bot.preguntar_mezcla(cx, m)
        except Exception as ex:  # una pregunta que falla no tumba la pasada
            log('factura', f'no pude preguntar #{m["pendiente"]["id"]}: {ex}')
    productos = 0 if calma else bot.preguntar_productos(cx)
    if nuevos or conteo or mandadas or productos:
        log(
            'ingesta',
            f'correos={nuevos} publicado={conteo.get("creado", 0)} '
            f'duplicado={conteo.get("duplicado", 0)} '
            f'seco={conteo.get("seco", 0)} preguntas={mandadas} '
            f'productos={productos}',
        )
    return nuevos


def hilo_ingesta(uid):
    cx = db.conectar()
    proximo_resumen = _proxima_hora(HORA_RESUMEN)
    proxima_manana = _proxima_hora(HORA_MANANA)
    proxima_concil = _proxima_hora(HORA_CONCILIAR)
    # Arranca vencido: si hay DSN, la primera vuelta ya carga. Al encender
    # esto por primera vez el dashboard lleva semanas viejo y no tiene sentido
    # hacerlo esperar una hora mas.
    proximo_export = fechas.ahora()
    proximo_tablero = fechas.ahora()
    fallos = 0
    try:
        while not _parar.is_set():
            try:
                pasada(cx, uid)
                fallos = 0
            except Exception as ex:
                fallos += 1
                log('ingesta', f'ERROR: {type(ex).__name__}: {ex}')
                traceback.print_exc()
                # no se avisa en cada fallo, para no volverse spam
                if fallos == 3:
                    _avisar(
                        f'⚠️ La ingesta lleva 3 fallos seguidos:\n'
                        f'<code>{type(ex).__name__}: {str(ex)[:300]}</code>'
                    )

            ahora = fechas.ahora()
            if proximo_resumen and ahora >= proximo_resumen:
                # A cada persona, el suyo. Antes solo Juan lo recibia, y con
                # los numeros de todos. Juan en calma ya no: su resumen es el
                # del domingo. El plan se le sincroniza igual.
                calma = _en_calma(cx)
                for u in db.almacen(cx).usuarios():
                    if not u['telegram_chat_id']:
                        continue
                    if u['id'] in calma:
                        _sincronizar_plan(cx, u)
                        continue
                    try:
                        bot.cmd_resumen(cx, u['telegram_chat_id'])
                        log('resumen', f'mandado a {u["nombre"]}')
                    except Exception as ex:
                        log('resumen', f'ERROR ({u["nombre"]}): {ex}')
                    _sincronizar_plan(cx, u)
                proximo_resumen = _proxima_hora(HORA_RESUMEN)

            if proxima_manana and ahora >= proxima_manana:
                chat = config.get('TELEGRAM_CHAT_ID_JUAN')
                # El /hoy de las 8 era de Juan; en calma lo reemplaza /mes.
                if chat and not bot.juan_en_calma():
                    try:
                        bot.cmd_hoy(cx, chat)
                        log('hoy', 'mandado')
                    except Exception as ex:
                        log('hoy', f'ERROR: {type(ex).__name__}: {ex}')
                proxima_manana = _proxima_hora(HORA_MANANA)

            # Los avisos de Juan: la VISA, la Rappi, la quincena, fin de mes,
            # el domingo y las alertas de presupuesto. Aislados: un Firefly
            # lento no puede tumbar la conciliacion ni el dashboard.
            try:
                for k in avisos.de_juan(cx):
                    log('avisos', f'mandado {k}')
            except Exception as ex:
                log('avisos', f'ERROR: {type(ex).__name__}: {ex}')

            if proxima_concil and ahora >= proxima_concil:
                try:
                    log('conciliar', 'cruzando extractos...')
                    conciliador.correr(cx, dry_run=not EN_SERIO)
                except Exception as ex:
                    log('conciliar', f'ERROR: {ex}')
                proxima_concil = _proxima_hora(HORA_CONCILIAR)

            if ahora >= proximo_export:
                try:
                    r = demonio.paso_cargar_postgres(cx, ensayo=not EXPORT_EN_SERIO)
                    if r and EXPORT_EN_SERIO:
                        log('metabase', ' '.join(f'{t}={n}' for t, n in r.items()))
                    elif r:
                        log(
                            'metabase',
                            'ENSAYO '
                            + ' '.join(
                                f'{t}: hoy {d["ahora"]} -> {d["irian"]}'
                                for t, d in r.items()
                                if isinstance(d, dict)
                            ),
                        )
                except Exception as ex:
                    # Que el dashboard no cargue no puede tumbar la ingesta:
                    # el correo y Firefly son lo importante.
                    log('metabase', f'ERROR: {type(ex).__name__}: {ex}')
                proximo_export = fechas.ahora() + timedelta(
                    minutes=EXPORT_INTERVALO_MIN
                )

            if EXPORT_EN_SERIO and ahora >= proximo_tablero:
                try:
                    r = avisos.tablero(cx)
                    if r:
                        log('tablero', ' '.join(f'{t}={n}' for t, n in r.items()))
                except Exception as ex:
                    log('tablero', f'ERROR: {type(ex).__name__}: {ex}')
                proximo_tablero = fechas.ahora() + timedelta(
                    minutes=TABLERO_INTERVALO_MIN
                )

            _parar.wait(INTERVALO_MIN * 60)
    finally:
        cx.close()


def limpiar_cola(cx):
    """Saca de la cola lo que nunca debio entrar. Es idempotente.

    Existe porque una version anterior aplicaba la marca de agua en el
    publicador, y el publicador solo mira los movimientos que ya tienen cuenta
    resuelta. Los viejos sin cuenta se quedaban en 'nuevo' para siempre, y el
    bot preguntaba por transacciones de hace meses. Ahora la marca se aplica al
    nacer, pero las filas que ya quedaron mal hay que arreglarlas.
    """
    marca = demonio.marca_de_agua()
    alm = db.almacen(cx)
    viejos = alm.descartar_anteriores_a(marca)
    sinfecha = alm.descartar_sin_fecha()
    if viejos or sinfecha:
        log(
            'limpieza',
            f'saque de la cola {viejos} anteriores a {marca} y {sinfecha} sin fecha',
        )

    # Reglas cuyo patron es solo una pasarela de pago. El sembrador aprendio
    # 'BOLD -> Inversion' del historico, con 9 aciertos, y desde ahi TODA compra
    # por Bold entraba como inversion con 0.88 de confianza: sin preguntar. Ya
    # no se pueden crear, pero las que quedaron hay que borrarlas, y se hace
    # aqui para que se arregle solo al redesplegar.
    for r in alm.reglas_de_pasarela():
        alm.borrar_regla(r['id'])
        log(
            'limpieza',
            f'borre la regla {r["patron"]!r} -> {r["categoria"]!r}: '
            f'es una pasarela, no un comercio',
        )

    abiertas = alm.contar_por_preguntar()
    log('inicio', f'preguntas abiertas: {abiertas}')


def _proxima_hora(hhmm):
    """El proximo datetime que caiga en esa hora. None si no esta configurada."""
    if not hhmm:
        return None
    try:
        h, m = [int(x) for x in str(hhmm).split(':')[:2]]
    except (ValueError, IndexError):
        return None
    ahora = fechas.ahora()
    objetivo = ahora.replace(hour=h, minute=m, second=0, microsecond=0)
    if objetivo <= ahora:
        objetivo += timedelta(days=1)
    return objetivo


# ------------------------------------------------------------------ hilo bot


def hilo_bot():
    cx = db.conectar()
    try:
        # El menu por defecto es el de siempre (lo ven los demas chats); el de
        # Juan, solo sus cuatro comandos.
        with contextlib.suppress(Exception):
            telegram.poner_comandos(list(bot.MENU_DE_SIEMPRE))
        chat_juan = config.get('TELEGRAM_CHAT_ID_JUAN')
        if chat_juan and bot.juan_en_calma():
            with contextlib.suppress(Exception):
                telegram.poner_comandos(list(bot.DESCRIPCIONES), chat=chat_juan)
        log('bot', f'escuchando como @{telegram.yo().get("username")}')
        while not _parar.is_set():
            try:
                for u in telegram.updates(espera=25):
                    try:
                        bot.manejar_update(cx, u)
                    except Exception:
                        traceback.print_exc()
            except telegram.TelegramError as ex:
                log('bot', f'telegram: {ex}')
                _parar.wait(10)
            except Exception as ex:
                log('bot', f'ERROR: {type(ex).__name__}: {ex}')
                _parar.wait(10)
    finally:
        cx.close()


# ---------------------------------------------------------------------- main


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog='finanzas servicio',
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        '--una-vuelta',
        action='store_true',
        help='una pasada de ingesta y sale, sin bot',
    )
    ap.add_argument(
        '--en-serio',
        action='store_true',
        help='publicar de verdad, sin importar el .env',
    )
    a = ap.parse_args(argv)

    # La bandera es de proceso: la leen el publicador y el bot.
    global EN_SERIO  # noqa: PLW0603
    if a.en_serio:
        EN_SERIO = True

    db.inicializar()
    cx = db.conectar()
    uid, _ = demonio.paso_asegurar_usuario(cx)
    if demonio.PROBLEMA_CON_PERSONAS:
        log('inicio', f'personas: {demonio.PROBLEMA_CON_PERSONAS}')
        _avisar(
            '⚠️ La configuración de las otras personas está rota y no la apliqué. '
            'Tu ingesta sigue normal; el bot no atiende a nadie más hasta que se '
            f'arregle:\n<code>{demonio.PROBLEMA_CON_PERSONAS[:300]}</code>'
        )

    n = db.almacen(cx).contar_reglas()
    if n == 0:
        log('inicio', 'sembrando reglas desde Firefly (primera vez)...')
        demonio.paso_sembrar(cx, uid)

    limpiar_cola(cx)

    log(
        'inicio',
        f'commit={config.get("GIT_SHA", "desconocido")[:12]} '
        f'construida={config.get("BUILD_FECHA", "desconocida")[:19]}',
    )
    log('inicio', f'base={db.ruta()}')
    log(
        'inicio',
        f'intervalo={INTERVALO_MIN}min  resumen={HORA_RESUMEN or "no"}  '
        f'conciliar={HORA_CONCILIAR or "no"}  '
        f'publicar={"EN SERIO" if EN_SERIO else "SECO"}',
    )
    log('inicio', f'marca de agua={demonio.marca_de_agua()}')

    if a.una_vuelta:
        pasada(cx, uid)
        cx.close()
        return 0
    cx.close()

    def apagar(*_):
        log('inicio', 'apagando...')
        _parar.set()

    for s in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(ValueError, AttributeError):
            signal.signal(s, apagar)

    hilos = [
        threading.Thread(target=hilo_ingesta, args=(uid,), name='ingesta', daemon=True),
        threading.Thread(target=hilo_bot, name='bot', daemon=True),
        threading.Thread(target=api.servir, args=(_parar,), name='api', daemon=True),
    ]
    for h in hilos:
        h.start()

    try:
        while not _parar.is_set() and any(h.is_alive() for h in hilos):
            time.sleep(1)
    except KeyboardInterrupt:
        _parar.set()
    for h in hilos:
        h.join(timeout=30)
    log('inicio', 'chao')
    return 0


if __name__ == '__main__':
    sys.exit(main())
