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
  dia 15     llego la quincena: arriendo, Mastercard y AMEX, y cuanto pasar a Nu
  fin de mes pasa a Nu lo que sobre de 2M en Bancolombia (las tarjetas cobran
             un mes despues, y la VISA del 2 llega antes de la quincena)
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
from finanzas.aplicacion import tablero
from finanzas.dominio import dinero as _dinero
from finanzas.dominio import fechas

# Lo acordado con Juan el 2026-12-05. Los montos de cada mes que cambian (el
# aporte de diciembre, la prima) van en `meses` o en `solo_en`, no en codigo.
MODELO: dict[str, Any] = {
    'cuenta': 'Bancolombia',
    'ahorro': 'Nu',
    'fondo': 'Fondo de emergencia',
    'objetivo_fondo': 25_000_000,
    # A fin de mes se dejan 2M en Bancolombia: la VISA cobra el 2 y la
    # quincena llega el 15. Lo de encima se va a Nu.
    'colchon_fin_de_mes': 2_000_000,
    # A mitad de mes no se baja de 800k: con 500k la quincena del 15 mandaba
    # 292k sueltos a Nu y dejaba la cuenta al borde. Juan quiere pasar la
    # prima y lo de fin de mes, no migajas.
    'colchon_quincena': 800_000,
    'ingresos': [
        {'concepto': 'Quincena', 'dia': 15, 'monto': 4_083_630},
        {'concepto': 'Quincena', 'dia': 30, 'monto': 4_083_630},
        {
            'concepto': 'Aporte Mariana',
            'dia': 15,
            'monto': 800_000,
            'aporte': True,
            'tolerancia': 0.05,
            'meses': {'2026-12': 635_001},
        },
        {
            'concepto': 'Prima',
            'dia': 20,
            'monto': 3_600_000,
            'solo_en': [12],
            'tolerancia': 0.15,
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
        'hora_fin_de_mes': 18,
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
    colchon_fin_de_mes: float
    colchon_quincena: float
    ingresos: tuple[Ingreso, ...]
    tarjetas: tuple[Tarjeta, ...]
    hora: int
    dia_quincena: int
    hora_fin_de_mes: int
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
        colchon_fin_de_mes=float(datos['colchon_fin_de_mes']),
        colchon_quincena=float(datos['colchon_quincena']),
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
            )
            for t in datos.get('tarjetas') or []
        ),
        hora=int(r.get('hora', 9)),
        dia_quincena=int(r.get('dia_quincena', 15)),
        hora_fin_de_mes=int(r.get('hora_fin_de_mes', 18)),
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
            salida.append((i, Evento(x[0], i.concepto, x[1], tipo='ingreso')))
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
    motivo: str  # 'Quincena', 'Prima', 'fin de mes'


def _piso(m: Modelo, d: date, fin: date) -> float:
    return m.colchon_fin_de_mes if d == fin else m.colchon_quincena


def serie(hoy: date, saldo: float, eventos: list[Evento]) -> dict[date, float]:
    """El saldo de la cuenta al final de cada dia, de hoy a fin de mes. Lo
    pendiente con fecha pasada se cuenta hoy: lo que se olvido no desaparece."""
    fin = fechas.fin_de_mes(hoy)
    s, d, salida = saldo, hoy, {}
    pendientes = [e for e in eventos if not e.hecho]
    while d <= fin:
        s += sum(e.monto for e in pendientes if max(e.fecha, hoy) == d)
        salida[d] = s
        d += timedelta(days=1)
    return salida


def traslados(
    m: Modelo, hoy: date, saldo: float, eventos: list[Evento], redondeo: float = 1000
) -> list[Traslado]:
    """Cuanto pasar a Nu y cuando.

    Despues de cada ingreso (la quincena, la prima) se puede pasar lo que
    sobre sin que la cuenta baje del colchon de mitad de mes ningun dia de
    ahi a fin de mes, con todo lo que falta por pagar. El ultimo dia se pasa
    lo que quede encima del colchon de fin de mes. El ultimo ingreso del mes
    (la quincena del 30) no tiene traslado propio: es el de fin de mes.
    """
    fin = fechas.fin_de_mes(hoy)
    s = serie(hoy, saldo, eventos)
    ingresos = [e for e in eventos if e.tipo == 'ingreso']
    ultimo = max((e.fecha for e in ingresos), default=None)
    puntos: dict[date, list[str]] = {}
    for e in ingresos:
        if e.fecha == ultimo or (e.hecho and e.fecha < hoy):
            continue
        d = max(e.fecha, hoy)
        if d < fin:
            puntos.setdefault(d, []).append(e.concepto)
    movido, salida = 0.0, []
    for d in sorted(puntos):
        holgura = min(v - movido - _piso(m, x, fin) for x, v in s.items() if x >= d)
        monto = math.floor(holgura / redondeo) * redondeo
        motivo = ' y '.join(dict.fromkeys(puntos[d]))
        salida.append(Traslado(d, max(monto, 0.0), motivo))
        movido += max(monto, 0.0)
    z = math.floor((s[fin] - movido - m.colchon_fin_de_mes) / redondeo) * redondeo
    salida.append(Traslado(fin, max(z, 0.0), 'fin de mes'))
    return salida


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
    if hoy == fechas.fin_de_mes(hoy) and hora >= m.hora_fin_de_mes:
        salida.append('fin_de_mes')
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


def _libres(x: Mes) -> list[str]:
    d = x.disponible
    lineas = []
    v = d.bolsillos.get(_disp.DIARIO)
    if v:
        lineas.append(
            f'🍽️ {_disp.DIARIO} <b>{_r(d.libre(_disp.DIARIO))}</b> → '
            f'<b>{_r(d.por_dia())}</b>/día ({d.dias} días)'
        )
    a = d.bolsillos.get(_disp.ANTOJOS)
    if a:
        extra = f' (ya sin {_r(a.reservado)} de planes)' if a.reservado else ''
        lineas.append(f'🛋️ {_disp.ANTOJOS} <b>{_r(d.libre(_disp.ANTOJOS))}</b>{extra}')
    i = d.bolsillos.get(_disp.IMPREVISTOS)
    if i:
        lineas.append(f'🩹 Imprevistos <b>{_r(d.libre(_disp.IMPREVISTOS))}</b>')
    lineas.append(
        f'🛒 Mercado {_r(d.mercado_gastado)} de {_r(d.mercado_gastado + d.mercado_falta)}'
        ' (lo que falta ya está apartado)'
    )
    if d.hueco:
        de = (
            ' y '.join(
                f'{"el " if n == _disp.APORTE else ""}{n} ({_r(v)})'
                for n, v in d.cubierto_por
            )
            or 'nadie'
        )
        lineas.append(
            f'🏠 A {_disp.ESENCIAL} le faltan {_r(d.hueco)} para arriendo, '
            f'servicios y mercado: los pone {de}.'
        )
    else:
        lineas.append(
            f'🏠 {_disp.ESENCIAL} alcanza para arriendo, servicios y mercado.'
        )
    if d.sin_cubrir:
        lineas.append(
            f'🚨 Faltan {_r(d.sin_cubrir)} que no tapa nadie: saldrían de Nu.'
        )
    return lineas


def _lineas_traslados(x: Mes) -> list[str]:
    salida = []
    for t in x.traslados:
        if t.motivo == 'fin de mes':
            salida.append(
                f'{_dia(t.fecha)} · <b>{_r(t.monto)}</b> (deja '
                f'{_r(x.modelo.colchon_fin_de_mes)} en {x.modelo.cuenta})'
            )
        elif t.monto:
            salida.append(
                f'{_dia(t.fecha)} · <b>{_r(t.monto)}</b> después de {t.motivo}'
            )
        else:
            salida.append(f'{_dia(t.fecha)} · nada con {t.motivo}: se va en pagos')
    return salida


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
            lineas.append(
                f'{"✅" if c.hecha else "⬜"} {_e(c.nombre)} {_r(c.precio)} · {c.presupuesto}'
            )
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
    t = next(
        (t for t in x.traslados if t.fecha == h and t.motivo != 'fin de mes'), None
    )
    if t and t.monto:
        lineas.append(f'🐷 Después pasa <b>{_p(t.monto)}</b> a {x.modelo.ahorro}.')
    else:
        lineas.append(
            f'🐷 Esta quincena no pases nada a {x.modelo.ahorro}: se va en pagos.'
        )
        sig = next((t for t in x.traslados if t.fecha > h and t.monto), None)
        if sig:
            cuando = (
                'a fin de mes' if sig.motivo == 'fin de mes' else f'con {sig.motivo}'
            )
            lineas.append(
                f'   Lo próximo: {_r(sig.monto)} {cuando} ({_dia(sig.fecha)}).'
            )
    return '\n'.join(lineas)


def texto_fin_de_mes(x: Mes) -> str | None:
    t = x.traslados[-1] if x.traslados else None
    if not t or t.monto < CENTAVOS:
        return None
    return (
        f'🐷 <b>Fin de mes: pasa {_p(t.monto)} a {x.modelo.ahorro}</b>\n'
        f'Deja {_p(x.modelo.colchon_fin_de_mes)} en {x.modelo.cuenta} para la VISA '
        f'del 2. {x.modelo.fondo}: {_r(x.fondo)} → {_r(x.fondo + t.monto)} '
        f'de {_r(x.modelo.objetivo_fondo)}.'
    )


def resumen_semana(gastos: list[dict]) -> tuple[float, dict[str, float]]:
    """Total de la semana y por presupuesto, de mayor a menor."""
    por: dict[str, float] = {}
    for g in gastos:
        n = g.get('presupuesto') or 'sin presupuesto'
        por[n] = por.get(n, 0.0) + float(g['monto'])
    return sum(por.values()), dict(sorted(por.items(), key=lambda p: -p[1]))


def texto_domingo(x: Mes, sin_identificar: list[Any]) -> str:
    """Tres lineas: la semana, lo libre, lo que viene. Y lo que no se supo."""
    total, por = resumen_semana(x.gastos_semana)
    partes = ', '.join(f'{n} {_r(v)}' for n, v in list(por.items())[:3])
    d = x.disponible
    lineas = [
        '🗓️ <b>Tu semana</b>',
        f'1. Gastaste {_r(total)}' + (f' ({partes}).' if partes else '.'),
        f'2. Libre de verdad: {_disp.DIARIO} {_r(d.por_dia())}/día · '
        f'{_disp.ANTOJOS} {_r(d.libre(_disp.ANTOJOS))}.',
    ]
    viene = [
        e
        for e in x.eventos
        if not e.hecho and x.hoy <= e.fecha <= x.hoy + timedelta(days=7)
    ]
    if viene:
        lineas.append(
            '3. Esta semana: '
            + ' · '.join(
                f'{e.concepto} {_r(abs(e.monto))} el {e.fecha.day}' for e in viene[:3]
            )
            + '.'
        )
    else:
        lineas.append('3. Esta semana no vence nada.')
    if sin_identificar:
        lineas += ['', f'❓ <b>{len(sin_identificar)}</b> sin identificar:']
        for p in sin_identificar[:5]:
            lineas.append(
                f'• {_p(abs(p["valor"]))} {p["fecha"]} — {_e(p["contraparte"] or "?")[:28]}'
            )
        lineas.append('/pendientes para decir qué son, con un toque.')
    return '\n'.join(lineas)


def texto_alerta(d: _disp.Disponible, nombre: str, umbral: int) -> str:
    if nombre == _disp.ESENCIAL:
        return (
            f'🚨 <b>{_disp.ESENCIAL} no alcanza</b> ni con el aporte y los otros '
            f'presupuestos: faltan {_r(d.sin_cubrir)}. /mes'
        )
    b = d.bolsillos[nombre]
    libre = d.libre(nombre)
    if umbral >= 100:
        cabeza = f'🔴 <b>{nombre} se acabó</b> (contando lo comprometido).'
    else:
        cabeza = (
            f'🟠 <b>{nombre} va en {b.usado * 100:.0f}%</b> contando lo comprometido.'
        )
    cola = f'Quedan {_r(libre)}'
    if nombre == _disp.DIARIO:
        cola += f', {_r(d.por_dia())} al día'
    return f'{cabeza}\n{cola}. /mes'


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
    nombres = list(saldos)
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
    tarjetas = []
    for t in m.tarjetas:
        nombre = _cuenta_de(t.patron, nombres)
        if nombre is None:
            continue
        pago = t.pago_del_mes(hoy)
        corte = t.corte_antes_de(pago)
        deuda_al_corte = 0.0
        if corte and nombre in ids:
            with contextlib.suppress(firefly.ApiError, KeyError, TypeError, ValueError):
                deuda_al_corte = -firefly.saldo_al(ids[nombre], str(corte))
        desde_abono = (
            (corte + timedelta(days=1)) if corte else pago - timedelta(days=12)
        )
        abonos = sum(
            x['monto']
            for x in movs
            if x['destino'] == nombre and desde_abono <= x['fecha'] <= hoy
        )
        e = pago_de_tarjeta(
            t,
            hoy,
            deuda_al_corte,
            abonos,
            -saldos.get(nombre, 0.0),
            extractos.get(t.nombre),
        )
        if e:
            tarjetas.append(e)
    fondo = _fondo_actual(m, saldos)
    x = armar(m, hoy, d, saldos.get(m.cuenta, 0.0), ingresos, tarjetas, fondo, lista)
    semana = hoy - timedelta(days=6)
    x.gastos_semana = [
        g for g in movs if g['tipo'] == 'withdrawal' and g['fecha'] >= semana
    ]
    return x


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
