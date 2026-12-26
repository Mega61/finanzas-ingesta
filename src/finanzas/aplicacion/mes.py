"""El mes de Juan: lo que entra, lo que sale, lo libre de verdad y lo que va a Nu.

Juan sentia que vivia al dia. El bot le mandaba de todo -- el tablero con
graficas a las 21, cuanto gastar a las 8, una pregunta por cada movimiento y
por cada producto del super -- y ninguno contestaba lo que importa: este mes
¿que entra, que tengo que pagar y cuando, que me queda libre de verdad, y
cuanto puedo guardar?

Esto lo contesta en un texto (/mes) y en cuatro avisos al mes, nada mas:

  dia 2      paga la VISA: el TOTAL, no el minimo (el debito automatico solo
             saca el minimo y lo demas cobra intereses)
  dia 10     el saldo de la Rappicard
  dia 15     llego la quincena: arriendo, Mastercard y AMEX
  dia 16     con todo pagado: cuanto pasar a Nu, y que cosa grande elegir
  domingo    la semana en tres lineas y las transferencias sin identificar

El modelo de plata (`MODELO`) son datos, no codigo: los sueldos, el aporte de
Mariana, las tarjetas con su corte y su pago, el colchon. Se cambia sin tocar
el codigo con MES_JSON en el entorno o con la llave `mes` del plan de caja; lo
que se dice ahi pisa lo de aqui, llave por llave.

Las cuentas (los traslados a Nu, que recordatorio toca hoy, las alertas de
presupuesto) son funciones puras; lo que lee Firefly va en `leer`.
"""

from __future__ import annotations

import calendar
import contextlib
import copy
import html
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from finanzas import config
from finanzas.adaptadores import firefly
from finanzas.adaptadores.almacen import Almacen
from finanzas.aplicacion import compras as _compras
from finanzas.aplicacion import disponible as _disp
from finanzas.aplicacion import plan as _plan
from finanzas.aplicacion import sobres as _sobres
from finanzas.aplicacion import tablero
from finanzas.dominio import dinero as _dinero
from finanzas.dominio import fechas

# Lo acordado con Juan el 2026-12-26. Antes se pasaba a Nu a fin de mes todo
# lo que sobrara de 2M; con las tarjetas cobrando el 2 y el 16 eso dejaba la
# cuenta en rojo a mitad de enero. Ahora se ahorra una vez, el 16, con todo
# pagado. El aporte de Mariana ya no se cuenta: si llega, es extra.
MODELO: dict[str, Any] = {
    'cuenta': 'Bancolombia',
    'ahorro': 'Nu',
    'fondo': 'Fondo de emergencia',
    'objetivo_fondo': 25_000_000,
    # Lo que va a Nu cada mes, si alcanza sin bajar del colchon. La prima va
    # encima.
    'ahorro_mensual': 750_000,
    'colchon': 800_000,
    'ingresos': [
        {'concepto': 'Quincena', 'dia': 15, 'monto': 4_083_630},
        {'concepto': 'Quincena', 'dia': 30, 'monto': 4_083_630},
        {
            # En diciembre de 2026 llego de 4.627.500 y se esperaban 3,6M:
            # no casaba, y el bot la siguio esperando con la plata ya gastada.
            'concepto': 'Prima',
            'dia': 15,
            'monto': 4_083_630,
            'solo_en': [6, 12],
            'tolerancia': 0.25,
            'extra': True,
        },
    ],
    # `patron` busca la cuenta en Firefly. `recordar` es el dia del aviso; las
    # que se recuerdan el dia de la quincena van en ese mensaje.
    'tarjetas': [
        {
            'nombre': 'VISA',
            'patron': 'visa',
            'corte': 16,
            'pago': 2,
            'recordar': 2,
            'nota': 'pago total sin intereses, no el mínimo',
            'debito_minimo': True,
            'cuotas': True,
            # El celular a 24 cuotas al 0%: el extracto lo suma al pago total,
            # pero solo hay que pagar la cuota. Saldo segun el extracto.
            'diferido': {
                'mes': '2026-12',
                'saldo': 3_928_883.83,
                'cuota': 261_954.58,
            },
        },
        {
            'nombre': 'Mastercard',
            'patron': 'master',
            'corte': 31,
            'pago': 16,
            'recordar': 15,
            'nota': 'aquí el mínimo es el total',
        },
        {
            'nombre': 'AMEX',
            'patron': 'amex|american',
            'corte': 31,
            'pago': 16,
            'recordar': 15,
            'nota': 'pago total',
            'cuotas': True,
        },
        {
            'nombre': 'Rappicard',
            'patron': 'rappi',
            'pago': 10,
            'recordar': 10,
            'saldo_completo': True,
        },
    ],
    'recordatorios': {
        'hora': 9,
        'dia_quincena': 15,
        'hora_domingo': 10,
    },
    # Solo se avisa de los que se gastan por decision propia: Esencial va
    # lleno de compromisos desde el dia 1 y avisaria siempre.
    'alertas': {
        'umbrales': [80, 100],
        'bolsillos': ['Vivir', 'Antojos', 'Imprevistos Esenciales'],
    },
}

# Cuanto puede diferir lo que llega de lo esperado para darlo por recibido, y
# cuantos dias antes o despues.
TOLERANCIA = 0.03
DIAS_ANTES, DIAS_DESPUES = 7, 10
# Lo proximo que se paga en el celular: el gimnasio no es noticia, la VISA si.
MONTO_VISIBLE = 100_000
# Debajo de esto una deuda es cero: los centavos de un redondeo no son deuda.
CENTAVOS = 1000


# ------------------------------------------------------------------ modelo


@dataclass(frozen=True)
class Ingreso:
    concepto: str
    monto: float
    dia: int | None = None
    fecha: date | None = None
    aporte: bool = False
    solo_en: tuple[int, ...] = ()
    meses: tuple[tuple[str, float], ...] = ()
    tolerancia: float = TOLERANCIA
    extra: bool = False  # la prima: se ahorra encima de lo de cada mes

    def en_el_mes(self, d: date) -> tuple[date, float] | None:
        """La fecha (corrida al viernes si cae en fin de semana) y el monto de
        este ingreso en el mes de `d`, o None si ese mes no hay."""
        mes = _compras.mes_de(d)
        monto = dict(self.meses).get(mes, self.monto)
        if not monto:
            return None
        if self.fecha:
            if _compras.mes_de(self.fecha) != mes:
                return None
            f = self.fecha
        else:
            if self.solo_en and d.month not in self.solo_en:
                return None
            f = _dia_del_mes(d, self.dia or 1)
        return _plan._habil_antes(f), float(monto)


@dataclass(frozen=True)
class Tarjeta:
    nombre: str
    patron: str
    pago: int
    corte: int | None = None
    recordar: int | None = None
    nota: str = ''
    # La Rappicard se recuerda por su saldo entero, sin corte.
    saldo_completo: bool = False
    # El debito automatico de la VISA saca solo el minimo.
    debito_minimo: bool = False
    # VISA y AMEX difieren solas las suscripciones en linea a 36 cuotas.
    cuotas: bool = False
    # Una compra a cuotas sin interes: (mes del extracto, saldo, cuota).
    diferido: tuple[str, float, float] | None = None

    def diferido_al(self, corte: date) -> float:
        """Lo que en ese corte se debe pero no hay que pagar todavia."""
        if not self.diferido:
            return 0.0
        mes, saldo, cuota = self.diferido
        a, m = map(int, mes.split('-'))
        pasados = (corte.year - a) * 12 + corte.month - m
        return max(saldo - pasados * cuota, 0.0)

    def pago_del_mes(self, d: date) -> date:
        return _dia_del_mes(d, self.pago)

    def corte_antes_de(self, pago: date) -> date | None:
        """El corte cuyo extracto se paga en `pago`: el ultimo antes de el."""
        if self.corte is None:
            return None
        c = _dia_del_mes(pago, self.corte)
        if c >= pago:
            anterior = pago.replace(day=1) - timedelta(days=1)
            c = _dia_del_mes(anterior, self.corte)
        return c


@dataclass(frozen=True)
class Modelo:
    cuenta: str
    ahorro: str
    fondo: str
    objetivo_fondo: float
    ahorro_mensual: float
    colchon: float
    ingresos: tuple[Ingreso, ...]
    tarjetas: tuple[Tarjeta, ...]
    hora: int
    dia_quincena: int
    hora_domingo: int
    umbrales: tuple[int, ...]
    bolsillos_con_alerta: tuple[str, ...]


def _dia_del_mes(d: date, dia: int) -> date:
    """El 31 de noviembre es el 30: la Mastercard «corta el ultimo dia»."""
    return date(d.year, d.month, min(dia, calendar.monthrange(d.year, d.month)[1]))


def _mezclar(base: dict[str, Any], encima: dict[str, Any] | None) -> dict[str, Any]:
    """Llave por llave; los diccionarios de adentro tambien se mezclan, las
    listas se reemplazan enteras (una lista de tarjetas a medias no sirve)."""
    salida = copy.deepcopy(base)
    for k, v in (encima or {}).items():
        if isinstance(v, dict) and isinstance(salida.get(k), dict):
            salida[k] = _mezclar(salida[k], v)
        else:
            salida[k] = v
    return salida


def modelo(encima: dict[str, Any] | None = None) -> Modelo:
    """El modelo de plata: MODELO, con MES_JSON y despues `encima` (la llave
    `mes` del plan de caja) por encima."""
    datos = MODELO
    crudo = config.get('MES_JSON')
    if crudo:
        with contextlib.suppress(json.JSONDecodeError, TypeError):
            datos = _mezclar(datos, json.loads(crudo))
    datos = _mezclar(datos, encima)
    r = datos.get('recordatorios') or {}
    al = datos.get('alertas') or {}
    return Modelo(
        cuenta=str(datos['cuenta']),
        ahorro=str(datos['ahorro']),
        fondo=str(datos['fondo']),
        objetivo_fondo=float(datos['objetivo_fondo']),
        ahorro_mensual=float(datos['ahorro_mensual']),
        colchon=float(datos['colchon']),
        ingresos=tuple(
            Ingreso(
                concepto=str(i['concepto']),
                monto=float(i.get('monto') or 0),
                dia=i.get('dia'),
                fecha=fechas.a_fecha(i['fecha']) if i.get('fecha') else None,
                aporte=bool(i.get('aporte')),
                solo_en=tuple(i.get('solo_en') or ()),
                meses=tuple(
                    (str(k), float(v)) for k, v in (i.get('meses') or {}).items()
                ),
                tolerancia=float(i.get('tolerancia') or TOLERANCIA),
                extra=bool(i.get('extra')),
            )
            for i in datos.get('ingresos') or []
        ),
        tarjetas=tuple(
            Tarjeta(
                nombre=str(t['nombre']),
                patron=str(t.get('patron') or t['nombre']),
                pago=int(t['pago']),
                corte=t.get('corte'),
                recordar=t.get('recordar'),
                nota=str(t.get('nota') or ''),
                saldo_completo=bool(t.get('saldo_completo')),
                debito_minimo=bool(t.get('debito_minimo')),
                cuotas=bool(t.get('cuotas')),
                diferido=(
                    (str(f['mes']), float(f['saldo']), float(f['cuota']))
                    if (f := t.get('diferido'))
                    else None
                ),
            )
            for t in datos.get('tarjetas') or []
        ),
        hora=int(r.get('hora', 9)),
        dia_quincena=int(r.get('dia_quincena', 15)),
        hora_domingo=int(r.get('hora_domingo', 10)),
        umbrales=tuple(int(u) for u in al.get('umbrales') or (80, 100)),
        bolsillos_con_alerta=tuple(al.get('bolsillos') or ()),
    )


# --------------------------------------------------------- lo que entra/sale


@dataclass
class Evento:
    fecha: date
    concepto: str
    monto: float  # + entra a la cuenta, - sale
    hecho: bool = False  # ya llego, o ya se pago
    tipo: str = 'cuenta'  # ingreso | tarjeta | cuenta
    nota: str = ''
    extra: bool = False


# Un ingreso que no llego en su fecha ni dos dias despues ya no se cuenta: el
# 26 de diciembre de 2026 el bot decia que se podian pasar 7,47M a Nu porque
# seguia sumando una prima que ya habia llegado y un aporte que no venia.
DIAS_DE_GRACIA = 2


def se_espera(e: Evento, hoy: date) -> bool:
    """Si ese evento todavia mueve la cuenta. Lo que hay que pagar si, aunque
    este vencido; lo que iba a entrar y no entro, no."""
    if e.hecho:
        return False
    return e.tipo != 'ingreso' or hoy <= e.fecha + timedelta(days=DIAS_DE_GRACIA)


def ingresos_del_mes(
    m: Modelo, hoy: date, depositos: list[tuple[date, float]]
) -> list[Evento]:
    """Lo que entra este mes, con ✓ si ya se ve en la cuenta.

    Cada deposito se usa una vez, y se emparejan primero los de monto exacto:
    la prima (≈3,6M, con holgura) no se puede quedar con una quincena.
    """
    salida: list[tuple[Ingreso, Evento]] = []
    for i in m.ingresos:
        x = i.en_el_mes(hoy)
        if x:
            salida.append(
                (i, Evento(x[0], i.concepto, x[1], tipo='ingreso', extra=i.extra))
            )
    usados: set[int] = set()
    for i, e in sorted(salida, key=lambda p: (p[0].tolerancia, p[1].fecha)):
        for k, (f, monto) in enumerate(depositos):
            if k in usados:
                continue
            if (
                not e.fecha - timedelta(days=DIAS_ANTES)
                <= f
                <= e.fecha + timedelta(days=DIAS_DESPUES)
            ):
                continue
            if abs(monto - e.monto) <= e.monto * i.tolerancia:
                usados.add(k)
                e.hecho, e.monto = True, monto
                break
    return sorted((e for _, e in salida), key=lambda e: (e.fecha, -e.monto))


def aporte_del_mes(m: Modelo, hoy: date) -> float:
    """Lo que Mariana pone este mes para Esencial (llegue o no todavia)."""
    total = 0.0
    for i in m.ingresos:
        x = i.en_el_mes(hoy) if i.aporte else None
        if x:
            total += x[1]
    return total


def pago_de_tarjeta(
    t: Tarjeta,
    hoy: date,
    deuda_al_corte: float,
    abonos: float,
    saldo_hoy: float,
    extracto: float | None = None,
) -> Evento | None:
    """El pago de esa tarjeta este mes, o None si no se debe nada.

    Lo que se paga es lo del extracto: lo que se debia el dia del corte, o lo
    que diga el extracto si el bot lo tiene. Lo que se abono despues del corte
    ya cuenta como pagado. La Rappicard va por su saldo de hoy.
    """
    fecha = t.pago_del_mes(hoy)
    if t.saldo_completo:
        if saldo_hoy < CENTAVOS and abonos < CENTAVOS:
            return None
        hecho = abonos >= CENTAVOS and saldo_hoy < abonos
        monto = abonos if hecho else saldo_hoy
        return Evento(fecha, t.nombre, -monto, hecho, 'tarjeta', t.nota)
    base = extracto if extracto is not None else deuda_al_corte
    if base < CENTAVOS:
        return None
    falta = max(0.0, base - abonos)
    hecho = falta < CENTAVOS
    return Evento(
        fecha, t.nombre, -(base if hecho else falta), hecho, 'tarjeta', t.nota
    )


# ------------------------------------------------------------ a Nu


@dataclass(frozen=True)
class Traslado:
    fecha: date
    monto: float
    motivo: str


def serie(hoy: date, saldo: float, eventos: list[Evento]) -> dict[date, float]:
    """El saldo de la cuenta al final de cada dia, de hoy a fin de mes. Lo
    pendiente con fecha pasada se cuenta hoy: lo que se olvido no desaparece."""
    fin = fechas.fin_de_mes(hoy)
    s, d, salida = saldo, hoy, {}
    pendientes = [e for e in eventos if se_espera(e, hoy)]
    while d <= fin:
        s += sum(e.monto for e in pendientes if max(e.fecha, hoy) == d)
        salida[d] = s
        d += timedelta(days=1)
    return salida


def traslados(
    m: Modelo, hoy: date, saldo: float, eventos: list[Evento], redondeo: float = 1000
) -> list[Traslado]:
    """Cuanto pasar a Nu este mes: una sola vez, el dia de elegir (el 16).

    Lo del mes mas la prima que ya haya llegado, sin que la cuenta baje del
    colchon ningun dia de ahi a fin de mes. Pasado el 16 no se propone nada:
    lo que hay en la cuenta es para las tarjetas que vienen.
    """
    if hoy.day > _disp.DIA_ELECCION:
        return []
    dia = _dia_del_mes(hoy, _disp.DIA_ELECCION)
    s = serie(hoy, saldo, eventos)
    holgura = min(v for d, v in s.items() if d >= dia) - m.colchon
    tope = m.ahorro_mensual + sum(e.monto for e in eventos if e.extra and e.hecho)
    monto = math.floor(min(holgura, tope) / redondeo) * redondeo
    return [Traslado(dia, max(monto, 0.0), 'ahorro del mes')]


# --------------------------------------------------------- que avisar hoy


def _fechas_de_aviso(hoy: date, dia: int) -> set[date]:
    """El dia `dia` de este mes y del siguiente, corrido al viernes si cae en
    fin de semana: el aviso de la VISA del 2 de enero (sabado) sale el 1, y
    el del domingo 2 de mayo sale el viernes 30 de abril."""
    sig = fechas.fin_de_mes(hoy) + timedelta(days=1)
    return {_plan._habil_antes(_dia_del_mes(x, dia)) for x in (hoy, sig)}


def recordatorios(
    m: Modelo, hoy: date, hora: int, llego_nomina: bool = False
) -> list[str]:
    """Las claves de los avisos que tocan hoy a esta hora. Quien los manda
    guarda cuales ya salieron: cada uno sale una vez por dia.

    La quincena sale apenas se ve la nomina en la cuenta, o a la hora de
    siempre si no se ve.
    """
    salida = []
    for t in m.tarjetas:
        if t.recordar is None or t.recordar == m.dia_quincena:
            continue
        if hoy in _fechas_de_aviso(hoy, t.recordar) and hora >= m.hora:
            salida.append(f'tarjeta:{t.nombre}')
    if hoy in _fechas_de_aviso(hoy, m.dia_quincena) and (
        hora >= m.hora or (llego_nomina and hora >= 7)
    ):
        salida.append('quincena')
    if hoy.day == _disp.DIA_ELECCION and hora >= m.hora:
        salida.append('eleccion')
    if hoy.weekday() == 6 and hora >= m.hora_domingo:
        salida.append('domingo')
    return salida


def alertas(
    m: Modelo, d: _disp.Disponible, ya: set[str]
) -> list[tuple[str, int, list[str]]]:
    """(bolsillo, umbral, claves a marcar) de los que cruzaron un umbral con
    lo libre de verdad y no se habian avisado este mes. Si cruza dos de una
    vez se avisa el mas alto, y se marcan los dos."""
    mes = _compras.mes_de(d.hoy)
    salida = []
    for nombre in m.bolsillos_con_alerta:
        b = d.bolsillos.get(nombre)
        if not b or not b.limite:
            continue
        cruzados = [u for u in sorted(m.umbrales) if b.usado * 100 >= u - 1e-9]
        if not cruzados:
            continue
        clave = f'bolsillo:{mes}:{nombre}:{cruzados[-1]}'
        if clave in ya:
            continue
        salida.append(
            (nombre, cruzados[-1], [f'bolsillo:{mes}:{nombre}:{u}' for u in cruzados])
        )
    if d.sin_cubrir >= CENTAVOS and f'sin_cubrir:{mes}' not in ya:
        salida.append((_disp.ESENCIAL, 100, [f'sin_cubrir:{mes}']))
    return salida


# ---------------------------------------------------------------- el mes


@dataclass
class Mes:
    hoy: date
    modelo: Modelo
    disponible: _disp.Disponible
    saldo: float  # Bancolombia hoy
    eventos: list[Evento]
    traslados: list[Traslado]
    fondo: float  # lo que hay hoy en el fondo de emergencia
    compras: list[_compras.Compra] = field(default_factory=list)
    gastos_semana: list[dict] = field(default_factory=list)
    proximos: list[Evento] = field(default_factory=list)  # pagos, tambien del otro mes

    def a_nu(self) -> float:
        return sum(t.monto for t in self.traslados)


def armar(
    m: Modelo,
    hoy: date,
    d: _disp.Disponible,
    saldo: float,
    ingresos: list[Evento],
    tarjetas: list[Evento],
    fondo: float,
    compras: list[_compras.Compra] | None = None,
) -> Mes:
    """Junta todo. Las cuentas fijas salen de las de Firefly que `disponible`
    ya sabe que faltan (el arriendo, EPM): las mismas que aparta."""
    cuentas = [Evento(c.vence, c.nombre, -c.monto) for c in d.cuentas]
    eventos = sorted(
        [*ingresos, *tarjetas, *cuentas], key=lambda e: (e.fecha, -e.monto)
    )
    return Mes(
        hoy,
        m,
        d,
        saldo,
        eventos,
        traslados(m, hoy, saldo, eventos),
        fondo,
        compras or [],
    )


# ---------------------------------------------------------------- textos


def _p(v: float) -> str:
    return _dinero.formatear(v, 'COP')


def _r(v: float) -> str:
    """Redondeado a miles: lo libre es una estimacion, no un saldo."""
    return _dinero.formatear(round(v, -3), 'COP')


def _e(v: Any) -> str:
    return html.escape(str(v), quote=False)


def _dia(d: date) -> str:
    return fechas.corta(d)


_MESES = _compras.NOMBRES_MES


def _cuadros(usado: float) -> str:
    llenos = min(max(round(usado * 10), 0), 10)
    return '▰' * llenos + '▱' * (10 - llenos)


def _linea_bolsillo(d: _disp.Disponible, nombre: str, icono: str) -> list[str]:
    b = d.bolsillos.get(nombre)
    if not b:
        return []
    return [
        f'{icono} <b>{_disp.etiqueta(nombre)}</b>: quedan <b>{_r(d.libre(nombre))}</b> '
        f'de {_r(b.limite)}',
        f'<code>{_cuadros(b.usado)}</code>',
    ]


def _eleccion(hoy: date) -> str:
    if _disp.se_elige(hoy):
        return 'Hoy puedes elegir una cosa grande de la lista.'
    return f'Eliges la próxima cosa grande el {_dia(_disp.proxima_eleccion(hoy))}.'


def _libres(x: Mes) -> list[str]:
    d = x.disponible
    lineas = [
        *_linea_bolsillo(d, _disp.DIARIO, '🍽️'),
        *_linea_bolsillo(d, _disp.ANTOJOS, '🛋️'),
        f'<i>{_eleccion(x.hoy)}</i>',
        f'🛒 Mercado {_r(d.mercado_gastado)} de '
        f'{_r(d.mercado_gastado + d.mercado_falta)}',
    ]
    if d.sin_cubrir:
        lineas.append(
            f'🚨 Faltan {_r(d.sin_cubrir)} para lo esencial que no tapa nadie.'
        )
    elif d.hueco:
        de = ' y '.join(f'{_disp.etiqueta(n)} ({_r(v)})' for n, v in d.cubierto_por)
        lineas.append(f'🏠 A lo esencial le faltan {_r(d.hueco)}: salen de {de}.')
    return lineas


def _lineas_traslados(x: Mes) -> list[str]:
    if not x.traslados:
        return ['Este mes ya no pases más: lo que hay es para las tarjetas.']
    return [
        f'{_dia(t.fecha)} · <b>{_r(t.monto)}</b>, con todo pagado'
        if t.monto
        else f'{_dia(t.fecha)} · nada este mes: se va en pagos'
        for t in x.traslados
    ]


def _fondo(x: Mes) -> str:
    obj = x.modelo.objetivo_fondo
    pct = x.fondo / obj * 100 if obj else 0
    linea = f'🐷 {x.modelo.fondo}: {_r(x.fondo)} de {_r(obj)} ({pct:.0f}%)'
    if x.a_nu():
        despues = x.fondo + x.a_nu()
        linea += f' → ~{_r(despues)} a fin de mes'
        if despues >= obj:
            linea += ' ✅ meta'
    return linea


def texto_mes(x: Mes) -> str:
    """/mes: el mes entero en un mensaje."""
    h = x.hoy
    lineas = [
        f'<b>📅 {_MESES[h.month - 1].capitalize()} {h.year}</b> · hoy {h.day}, '
        f'quedan {x.disponible.dias} días',
        f'🏦 {x.modelo.cuenta} {_p(x.saldo)}',
        '',
        '<b>Entra</b>',
    ]
    for e in (e for e in x.eventos if e.tipo == 'ingreso'):
        marca = '✓' if e.hecho else ('⏳' if e.fecha >= h else '⚠️ no ha llegado')
        lineas.append(f'{_dia(e.fecha)} · {e.concepto} {_p(e.monto)} {marca}')
    lineas += ['', '<b>Sale</b>']
    pagadas = []
    for e in (e for e in x.eventos if e.tipo != 'ingreso'):
        if e.hecho:
            pagadas.append(e.concepto)
            continue
        cola = (
            ' — <i>pago total</i>' if e.tipo == 'tarjeta' and 'total' in e.nota else ''
        )
        vencida = ' ⚠️ vencida' if e.fecha < h else ''
        lineas.append(f'{_dia(e.fecha)} · {e.concepto} {_p(-e.monto)}{cola}{vencida}')
    if pagadas:
        lineas.append('✓ ya pagadas: ' + ', '.join(pagadas))
    lineas += ['', '<b>Libre de verdad</b>', *_libres(x)]
    del_mes = [c for c in x.compras if c.mes == _compras.mes_de(h)]
    if del_mes:
        lineas += ['', '<b>Planes del mes</b>']
        for c in del_mes:
            lineas.append(f'{"✅" if c.hecha else "⬜"} {_e(c.nombre)} {_r(c.precio)}')
    lineas += ['', f'<b>A {x.modelo.ahorro}</b>', *_lineas_traslados(x), _fondo(x)]
    return '\n'.join(lineas)


def texto_tarjeta(x: Mes, nombre: str) -> str | None:
    """El aviso del dia de pago de una tarjeta. None si no hay nada que
    pagar: un aviso de «paga 0» es ruido."""
    e = next(
        (e for e in x.eventos if e.tipo == 'tarjeta' and e.concepto == nombre), None
    )
    t = next((t for t in x.modelo.tarjetas if t.nombre == nombre), None)
    if e is None or e.hecho or t is None:
        return None
    vence = f'(vence el {_dia(e.fecha)})'
    if t.saldo_completo:
        return f'💳 <b>{nombre}: debes {_p(-e.monto)}</b> {vence}'
    lineas = [f'💳 <b>Paga la {nombre}: {_p(-e.monto)}</b> {vence}']
    if t.nota:
        lineas.append(f'<i>{t.nota[0].upper()}{t.nota[1:]}.</i>')
    if t.debito_minimo:
        lineas.append(
            'El débito automático solo saca el mínimo: entra y paga el total.'
        )
    if t.cuotas:
        lineas.append('Si ves suscripciones a 36 cuotas, pásalas a 1 cuota.')
    return '\n'.join(lineas)


def texto_quincena(x: Mes) -> str:
    """El dia 15: que llego, que pagar hoy y cuanto pasar a Nu."""
    h = x.hoy
    entra = [
        e for e in x.eventos if e.tipo == 'ingreso' and -3 <= (e.fecha - h).days <= 1
    ]
    lineas = ['💼 <b>Quincena</b>']
    if entra:
        lineas.append(
            ' · '.join(
                f'{e.concepto} {_p(e.monto)} {"✓" if e.hecho else "⏳"}' for e in entra
            )
        )
    pagar = [
        e
        for e in x.eventos
        if e.tipo != 'ingreso' and not e.hecho and e.fecha <= h + timedelta(days=2)
    ]
    if pagar:
        lineas.append(f'<b>Paga desde {x.modelo.cuenta}:</b>')
        for e in pagar:
            cola = ' (pago total)' if e.tipo == 'tarjeta' else ''
            lineas.append(
                f'• {e.concepto} {_p(-e.monto)}{cola} — vence {_dia(e.fecha)}'
            )
        lineas.append(f'Total {_p(-sum(e.monto for e in pagar))}')
    del_dia = {
        t.nombre for t in x.modelo.tarjetas if t.recordar == x.modelo.dia_quincena
    }
    ya = [e.concepto for e in x.eventos if e.concepto in del_dia and e.hecho]
    if ya:
        lineas.append('✓ ya pagadas: ' + ', '.join(ya))
    lineas.append(
        f'🐷 A {x.modelo.ahorro}, nada todavía: el {_disp.DIA_ELECCION}, con todo '
        'pagado, te digo cuánto.'
    )
    return '\n'.join(lineas)


def texto_eleccion(x: Mes, ideas: list[_compras.Idea] | None = None) -> str:
    """El 16: lo que falta por pagar, lo que va a Nu y que cosa grande elegir."""
    h, d = x.hoy, x.disponible
    lineas = ['🗓️ <b>Hoy se ahorra y se elige</b>']
    faltan = [
        e for e in x.eventos if e.tipo != 'ingreso' and not e.hecho and e.fecha <= h
    ]
    if faltan:
        lineas.append(
            '1. Primero paga: '
            + ', '.join(f'{e.concepto} {_p(-e.monto)}' for e in faltan)
            + '.'
        )
    else:
        lineas.append('1. Todo pagado ✅')
    monto = x.a_nu()
    lineas.append(
        f'2. Pasa <b>{_p(monto)}</b> a {x.modelo.ahorro}.'
        if monto >= CENTAVOS
        else f'2. A {x.modelo.ahorro}, nada este mes: no alcanza sin apretarte.'
    )
    b = d.bolsillos.get(_disp.ANTOJOS)
    # Lo que ya esta en la lista de este mes tiene su plata apartada: para
    # elegir se mira todo el bolsillo, no lo que sobra despues de apartar.
    hay = max(b.libre + b.reservado, 0.0) if b else 0.0
    lineas.append(
        f'3. {_disp.etiqueta(_disp.ANTOJOS)}: tienes <b>{_r(hay)}</b>. Elige una:'
    )
    mes = _compras.mes_de(h)
    opciones = [
        (c.nombre, c.precio)
        for c in x.compras
        if not c.hecha and (c.mes is None or c.mes <= mes)
    ]
    opciones += [(i.nombre, i.objetivo) for i in ideas or []]
    for nombre, precio in opciones[:8]:
        marca = '✅' if precio <= hay else '⏳'
        lineas.append(f'{marca} {_e(nombre)} {_r(precio)}')
    if not opciones:
        lineas.append('La lista está vacía: «/quiero silla 600k» agrega.')
    lineas.append('<i>Lo que no uses se suma al otro mes.</i>')
    return '\n'.join(lineas)


def resumen_semana(gastos: list[dict]) -> tuple[float, dict[str, float]]:
    """Total de la semana y por presupuesto, de mayor a menor."""
    por: dict[str, float] = {}
    for g in gastos:
        n = g.get('presupuesto') or 'sin presupuesto'
        por[n] = por.get(n, 0.0) + float(g['monto'])
    return sum(por.values()), dict(sorted(por.items(), key=lambda p: -p[1]))


def texto_domingo(x: Mes, sin_identificar: list[Any]) -> str:
    """La semana, los dos bolsillos y lo que viene. Y lo que no se supo."""
    _total, por = resumen_semana(x.gastos_semana)
    d = x.disponible
    lineas = [
        '🗓️ <b>Tu semana</b>',
        f'Vivir {_r(por.get(_disp.DIARIO, 0))} · '
        f'{_disp.etiqueta(_disp.ANTOJOS)} {_r(por.get(_disp.ANTOJOS, 0))}',
        '',
        *_linea_bolsillo(d, _disp.DIARIO, '🍽️'),
        *_linea_bolsillo(d, _disp.ANTOJOS, '🛋️'),
        '',
    ]
    viene = [e for e in x.proximos if e.fecha <= x.hoy + timedelta(days=7)]
    if viene:
        lineas.append(
            '💳 Esta semana: '
            + ' · '.join(
                f'{e.concepto} {_r(abs(e.monto))} el {_dia(e.fecha)}' for e in viene[:3]
            )
        )
    else:
        lineas.append('💳 Esta semana no vence nada.')
    if sin_identificar:
        lineas += [
            '',
            f'❓ <b>{len(sin_identificar)}</b> sin identificar. '
            'Un toque cada una en Plata o en /pendientes.',
        ]
    return '\n'.join(lineas)


# Dos compras grandes en diez dias ya es una racha: asi se fueron 1,67M del 1
# al 5 de septiembre y 2,28M del 9 al 19 de diciembre de 2026.
DIAS_RACHA = 10
COMPRAS_RACHA = 2
RACHA_DESDE = date(2027, 1, 1)


def racha(gastos: list[dict], hoy: date) -> list[dict]:
    """Las compras grandes de los ultimos diez dias, si ya son una racha."""
    desde = max(hoy - timedelta(days=DIAS_RACHA - 1), RACHA_DESDE)
    grandes = [
        g
        for g in gastos
        if g['tipo'] == 'withdrawal'
        and g.get('presupuesto') == _disp.ANTOJOS
        and g['monto'] >= _disp.GRANDE
        and desde <= g['fecha'] <= hoy
    ]
    return grandes if len(grandes) >= COMPRAS_RACHA else []


# El mercado se parte en dos: del 16 al 24 de diciembre de 2026 se fueron 735
# mil en compras seguidas, y la meta del mes no lo dejaba ver.
TOPE_MERCADO_QUINCENA = 600_000
MERCADO_DESDE = date(2027, 1, 1)


def mercado_pasado(gastos: list[dict], hoy: date) -> float | None:
    """Lo que va de mercado en la quincena, si ya paso el tope."""
    if hoy < MERCADO_DESDE:
        return None
    desde = _sobres.quincena(hoy)[0]
    van = sum(
        g['monto']
        for g in gastos
        if g['tipo'] == 'withdrawal'
        and g.get('categoria') == _disp.MERCADO
        and desde <= g['fecha'] <= hoy
    )
    return van if van > TOPE_MERCADO_QUINCENA else None


def texto_mercado_pasado(van: float, hoy: date) -> str:
    hasta = _sobres.quincena(hoy)[1]
    return (
        f'🛒 <b>Mercado: {_r(van)} esta quincena</b>, el tope es '
        f'{_r(TOPE_MERCADO_QUINCENA)}.\n'
        f'Hasta el {_dia(hasta)}, solo lo que falte en la casa.'
    )


def texto_racha(grandes: list[dict], hoy: date) -> str:
    return (
        f'✋ <b>Van {len(grandes)} compras grandes en {DIAS_RACHA} días</b>: '
        f'{_r(sum(g["monto"] for g in grandes))}.\n'
        f'La próxima, a la lista: eliges el {_dia(_disp.proxima_eleccion(hoy))}. '
        '«/quiero nombre precio»'
    )


def texto_alerta(d: _disp.Disponible, nombre: str, umbral: int) -> str:
    if nombre == _disp.ESENCIAL:
        return (
            f'🚨 <b>{_disp.ESENCIAL} no alcanza</b> ni con el aporte y los otros '
            f'presupuestos: faltan {_r(d.sin_cubrir)}. /mes'
        )
    b = d.bolsillos[nombre]
    libre = d.libre(nombre)
    if umbral >= 100:
        cabeza = f'🔴 <b>{_disp.etiqueta(nombre)} se acabó</b> por este mes.'
    else:
        cabeza = f'🟠 <b>{_disp.etiqueta(nombre)} va en {b.usado * 100:.0f}%</b>.'
    return f'{cabeza}\nQuedan {_r(libre)} y faltan {d.dias} días. /mes'


# --------------------------------------------------------------- Firefly


def _movimientos(desde: date, hasta: date) -> list[dict]:
    """Los movimientos de Firefly de esas fechas, por pata: cada traslado da
    una salida y una entrada."""
    salida = []
    for t in firefly.get_all(f'/api/v1/transactions?start={desde}&end={hasta}'):
        for s in t['attributes']['transactions']:
            try:
                monto = abs(float(s.get('amount') or 0))
            except (TypeError, ValueError):
                continue
            salida.append(
                {
                    'fecha': fechas.a_fecha(str(s.get('date'))[:10]),
                    'tipo': (s.get('type') or '').lower(),
                    'monto': monto,
                    'origen': s.get('source_name') or '',
                    'destino': s.get('destination_name') or '',
                    'presupuesto': s.get('budget_name'),
                    'categoria': s.get('category_name'),
                }
            )
    return [x for x in salida if x['fecha']]


def _cuenta_de(patron: str, nombres: list[str]) -> str | None:
    rx = re.compile(patron, re.I)
    return next((n for n in nombres if rx.search(n)), None)


def _extractos(datos_plan: dict[str, Any] | None, m: Modelo, hoy: date) -> dict:
    """Lo que dice el plan de caja de cada extracto: «un extracto ya cortado y
    sin pagar va en el plan como compromiso» (plan.py). Si esta, manda."""
    salida: dict[str, float] = {}
    for c in (datos_plan or {}).get('compromiso') or []:
        f = fechas.a_fecha(str(c.get('fecha') or '')[:10]) if c.get('fecha') else None
        if not f or _compras.mes_de(f) != _compras.mes_de(hoy):
            continue
        for t in m.tarjetas:
            if re.search(t.patron, str(c.get('concepto') or ''), re.I):
                with contextlib.suppress(TypeError, ValueError):
                    salida[t.nombre] = abs(float(c['monto']))
    return salida


def _vigente(alm: Almacen, uid: int) -> dict[str, Any] | None:
    try:
        v = _plan.vigente(alm, uid)
    except _plan.PlanInvalido:
        return None
    return v[1] if v else None


def disponible_de(alm: Almacen, uid: int, hoy: date | None = None, cx=None):
    """Lo libre de verdad con las compras planeadas y el aporte de Mariana.
    Es lo que usan /puedo, /hoy y las alertas."""
    hoy = hoy or fechas.hoy()
    m = modelo((_vigente(alm, uid) or {}).get('mes'))
    res = _compras.reservas(_compras.de(alm, uid), _compras.mes_de(hoy))
    return m, _disp.leer(hoy, cx=cx, reservas=res, aporte=aporte_del_mes(m, hoy))


def leer(alm: Almacen, uid: int, hoy: date | None = None, cx=None) -> Mes:
    hoy = hoy or fechas.hoy()
    datos_plan = _vigente(alm, uid)
    m = modelo((datos_plan or {}).get('mes'))
    lista = _compras.de(alm, uid)
    d = _disp.leer(
        hoy,
        cx=cx,
        reservas=_compras.reservas(lista, _compras.mes_de(hoy)),
        aporte=aporte_del_mes(m, hoy),
    )
    saldos = tablero.saldos()
    desde = hoy.replace(day=1) - timedelta(days=40)
    movs = _movimientos(desde, hoy)
    depositos = [
        (x['fecha'], x['monto'])
        for x in movs
        if x['destino'] == m.cuenta and x['tipo'] in ('deposit', 'transfer')
    ]
    ingresos = ingresos_del_mes(m, hoy, depositos)
    extractos = _extractos(datos_plan, m, hoy)
    try:
        ids = {n: v['id'] for n, v in firefly.accounts_index().items()}
    except firefly.ApiError:
        ids = {}
    tarjetas = _pagos_de_tarjetas(m, hoy, hoy, saldos, ids, movs, extractos)
    fondo = _fondo_actual(m, saldos)
    x = armar(m, hoy, d, saldos.get(m.cuenta, 0.0), ingresos, tarjetas, fondo, lista)
    x.proximos = _proximos(m, hoy, x.eventos, datos_plan, saldos, ids, movs)
    semana = hoy - timedelta(days=6)
    x.gastos_semana = [
        g for g in movs if g['tipo'] == 'withdrawal' and g['fecha'] >= semana
    ]
    return x


def _pagos_de_tarjetas(
    m: Modelo,
    ref: date,
    hoy: date,
    saldos: dict[str, float],
    ids: dict[str, str],
    movs: list[dict],
    extractos: dict[str, float],
) -> list[Evento]:
    """Lo que cobra cada tarjeta en el mes de `ref`. Si el corte aun no llega,
    lo que se debe hoy: es lo minimo que va a cobrar."""
    salida = []
    for t in m.tarjetas:
        nombre = _cuenta_de(t.patron, list(saldos))
        if nombre is None:
            continue
        pago = t.pago_del_mes(ref)
        # La Rappicard no tiene corte: pasado su dia, lo que se deba es del
        # pago siguiente, no uno vencido.
        if t.saldo_completo and (pago < hoy or (ref > hoy and t.pago >= hoy.day)):
            continue
        corte = t.corte_antes_de(pago)
        debe_hoy = -saldos.get(nombre, 0.0)
        deuda_al_corte = 0.0
        if corte and corte >= hoy:
            deuda_al_corte = debe_hoy - t.diferido_al(corte)
        elif corte and nombre in ids:
            with contextlib.suppress(firefly.ApiError, KeyError, TypeError, ValueError):
                deuda_al_corte = -firefly.saldo_al(
                    ids[nombre], str(corte)
                ) - t.diferido_al(corte)
        desde = (corte + timedelta(days=1)) if corte else pago - timedelta(days=12)
        abonos = sum(
            x['monto']
            for x in movs
            if x['destino'] == nombre and desde <= x['fecha'] <= hoy
        )
        e = pago_de_tarjeta(
            t, ref, deuda_al_corte, abonos, debe_hoy, extractos.get(t.nombre)
        )
        if e:
            salida.append(e)
    return salida


def _proximos(
    m: Modelo,
    hoy: date,
    eventos: list[Evento],
    datos_plan: dict[str, Any] | None,
    saldos: dict[str, float],
    ids: dict[str, str],
    movs: list[dict],
) -> list[Evento]:
    """Lo que hay que pagar de aqui al 16 del otro mes, en orden. El 26 de
    diciembre lo que importa es la VISA de enero, y /mes solo mira diciembre."""
    sig = fechas.fin_de_mes(hoy) + timedelta(days=1)
    salida = [e for e in eventos if e.tipo != 'ingreso' and not e.hecho]
    salida += [
        e
        for e in _pagos_de_tarjetas(
            m, sig, hoy, saldos, ids, movs, _extractos(datos_plan, m, sig)
        )
        if not e.hecho
    ]
    with contextlib.suppress(firefly.ApiError):
        salida += [
            Evento(c.vence, c.nombre, -c.monto) for c in _disp.cuentas_del_mes(sig)
        ]
    return sorted(salida, key=lambda e: (e.fecha, e.monto))


def para_celular(x: Mes) -> dict[str, Any]:
    """Lo que pinta Plata: los dos bolsillos, cuanto va del mes, lo proximo
    que se paga y la lista del 16. Los montos en pesos redondos."""
    d, h = x.disponible, x.hoy

    def bolsillo(nombre: str) -> dict[str, int]:
        b = d.bolsillos.get(nombre)
        return {
            'meta': round(b.limite) if b else 0,
            'libre': round(d.libre(nombre)),
        }

    p = next((e for e in x.proximos if -e.monto >= MONTO_VISIBLE), None)
    return {
        'vivir': bolsillo(_disp.DIARIO),
        'grandes': bolsillo(_disp.ANTOJOS),
        'eliges': _disp.proxima_eleccion(h),
        'eliges_hoy': _disp.se_elige(h),
        'va_del_mes': round(h.day / fechas.fin_de_mes(h).day * 100),
        'proximo': (
            {'concepto': p.concepto, 'monto': round(-p.monto), 'fecha': p.fecha}
            if p
            else None
        ),
        'lista': [
            {'nombre': c.nombre, 'precio': round(c.precio), 'mes': c.mes}
            for c in sorted(x.compras, key=lambda c: c.mes or '9999')
            if not c.hecha
        ][:4],
    }


def _fondo_actual(m: Modelo, saldos: dict[str, float]) -> float:
    """La alcancia del fondo si existe; si no, el saldo de la cuenta de ahorro."""
    with contextlib.suppress(firefly.ApiError, KeyError, TypeError, ValueError):
        for a in firefly.alcancias():
            at = a['attributes']
            if at.get('name') == m.fondo:
                return float(at.get('current_amount') or 0)
    return saldos.get(m.ahorro, 0.0)


def llego_nomina(m: Modelo, hoy: date) -> bool:
    """Si la quincena de hoy ya se ve en la cuenta: el aviso del 15 sale
    apenas llega la plata y no espera a las 9."""
    q = next((i for i in m.ingresos if not i.aporte and i.dia == m.dia_quincena), None)
    if q is None:
        return False
    x = q.en_el_mes(hoy)
    if not x:
        return False
    movs = _movimientos(hoy - timedelta(days=3), hoy)
    return any(
        mv['destino'] == m.cuenta and abs(mv['monto'] - x[1]) <= x[1] * q.tolerancia
        for mv in movs
    )
