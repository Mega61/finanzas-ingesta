"""Las compras planeadas: lo que se quiere comprar, con precio y mes.

El bot decia que en Antojos quedaban 1,4M el 5 de diciembre, y Juan ya tenia
pensados los zapatos y el perfume de Mariana. Esa plata no estaba libre: tenia
nombre. Una compra planeada para este mes aparta su precio en su presupuesto
(ver `disponible.calcular`) hasta que se marca hecha; una de otro mes no
aparta nada todavia, y una sin mes es solo una idea.

    /quiero audifonos 250k             este mes, Antojos (por las palabras)
    /quiero sofa 1,2M marzo            marzo que viene
    /quiero monitor 800000 2027-03
    /compre audifonos                  ya esta: deja de apartar

La lectura del texto (`leer_pedido`) y el apartado por presupuesto
(`reservas`) son puros; lo que toca la base o Firefly va al final.
"""

from __future__ import annotations

import contextlib
import html
import re
from dataclasses import dataclass
from datetime import date

from finanzas.adaptadores import firefly
from finanzas.adaptadores.almacen import Almacen
from finanzas.aplicacion import disponible
from finanzas.dominio import dinero as _dinero
from finanzas.dominio import texto as _texto

# Si las palabras no dicen de donde sale, sale de Antojos: lo que se planea
# comprar casi nunca es mercado ni arriendo.
POR_DEFECTO = disponible.ANTOJOS

# Sin letra pegada adelante: en «PS5 2,5M» el precio no es el 5 de la consola.
_MONTO = re.compile(r'(?<!\w)(\d[\d.,]*)\s*(k|mil|m|millon(?:es)?|palos?)?\b', re.I)

MESES = {
    'enero': 1,
    'febrero': 2,
    'marzo': 3,
    'abril': 4,
    'mayo': 5,
    'junio': 6,
    'julio': 7,
    'agosto': 8,
    'septiembre': 9,
    'setiembre': 9,
    'octubre': 10,
    'noviembre': 11,
    'diciembre': 12,
    'ene': 1,
    'feb': 2,
    'mar': 3,
    'abr': 4,
    'jun': 6,
    'jul': 7,
    'ago': 8,
    'sep': 9,
    'oct': 10,
    'nov': 11,
    'dic': 12,
}
NOMBRES_MES = [
    'enero',
    'febrero',
    'marzo',
    'abril',
    'mayo',
    'junio',
    'julio',
    'agosto',
    'septiembre',
    'octubre',
    'noviembre',
    'diciembre',
]

_ISO = re.compile(r'\b(20\d\d)-(\d\d?)\b')
_BARRA = re.compile(r'\b(\d\d?)/(20\d\d)\b')
_SIN_MES = re.compile(r'\b(sin mes|algun dia|alguna vez|despues)\b')
_PROXIMO = re.compile(r'\b(proximo mes|mes que viene|el otro mes)\b')
_ESTE = re.compile(r'\b(este mes)\b')
# Lo que sobra alrededor del nombre: «/quiero UNOS audifonos PARA enero».
_RELLENO = {
    'un',
    'una',
    'unos',
    'unas',
    'el',
    'la',
    'los',
    'las',
    'en',
    'para',
    'de',
    'por',
}


@dataclass(frozen=True)
class Pedido:
    nombre: str
    precio: float
    mes: str | None  # 'YYYY-MM', o None si es una idea sin mes
    presupuesto: str


@dataclass(frozen=True)
class Compra:
    id: int
    nombre: str
    precio: float
    mes: str | None
    presupuesto: str
    hecha: bool


def _valor(m: re.Match) -> float | None:
    sufijo = (m.group(2) or '').lower()
    numero = m.group(1).rstrip('.,')
    try:
        if sufijo in ('m', 'millon', 'millones', 'palo', 'palos'):
            return float(numero.replace(',', '.')) * 1_000_000
        valor = _dinero.parse_monto(numero)
    except ValueError:
        return None
    return valor * 1000 if sufijo in ('k', 'mil') else valor


def _el_precio(texto: str) -> re.Match | None:
    """El numero mas grande es el precio: en «2 sillas 300k» no es el 2."""
    mejor, valor = None, 0.0
    for m in _MONTO.finditer(texto or ''):
        v = _valor(m)
        if v and v > valor:
            mejor, valor = m, v
    return mejor


def leer_monto(texto: str) -> float | None:
    """«180000», «180.000», «180k», «180 mil», «1,2M». None si no hay."""
    m = _el_precio(texto)
    return _valor(m) if m else None


def mes_de(d: date) -> str:
    return f'{d.year:04d}-{d.month:02d}'


def _mes_desde(anio: int, mes: int) -> str | None:
    return f'{anio:04d}-{mes:02d}' if 1 <= mes <= 12 else None


def leer_pedido(texto: str, hoy: date) -> Pedido | None:
    """«audifonos 250k enero» -> Pedido. None si no hay precio.

    El mes por nombre es el proximo que tenga ese nombre: en diciembre,
    «marzo» es marzo del año que viene, no el que ya paso.
    """
    crudo = (texto or '').strip()
    if not crudo:
        return None
    plano = _texto.sin_tildes(crudo).lower()
    mes: str | None = mes_de(hoy)
    resto, sin_decir = plano, False
    if m := _ISO.search(resto):
        mes = _mes_desde(int(m.group(1)), int(m.group(2)))
        resto = resto[: m.start()] + ' ' + resto[m.end() :]
    elif m := _BARRA.search(resto):
        mes = _mes_desde(int(m.group(2)), int(m.group(1)))
        resto = resto[: m.start()] + ' ' + resto[m.end() :]
    elif m := _SIN_MES.search(resto):
        mes = None
        resto = resto[: m.start()] + ' ' + resto[m.end() :]
    elif m := _PROXIMO.search(resto):
        sig = date(hoy.year + (hoy.month == 12), hoy.month % 12 + 1, 1)
        mes = mes_de(sig)
        resto = resto[: m.start()] + ' ' + resto[m.end() :]
    elif m := _ESTE.search(resto):
        resto = resto[: m.start()] + ' ' + resto[m.end() :]
    else:
        palabras = resto.split()
        # Solo la ULTIMA palabra que sea un mes: «zapatos para mar» no existe,
        # pero «mar» al final si se lee como marzo, y «mayo» en medio de un
        # nombre no se roba.
        if palabras and palabras[-1] in MESES:
            n = MESES[palabras[-1]]
            anio = hoy.year + (n < hoy.month)
            mes = _mes_desde(anio, n)
            resto = ' '.join(palabras[:-1])
        else:
            sin_decir = True
    m = _el_precio(resto)
    precio = _valor(m) if m else None
    if not precio:
        return None
    resto = resto[: m.start()] + ' ' + resto[m.end() :]
    # El nombre se toma del texto original (con tildes y mayusculas), palabra
    # por palabra, quitando lo que se uso para el precio y el mes.
    quedan = resto.split()
    nombre_palabras = []
    for w in crudo.split():
        wp = _texto.sin_tildes(w).lower()
        if wp in quedan:
            quedan.remove(wp)
            nombre_palabras.append(w)
    while nombre_palabras and nombre_palabras[0].lower() in _RELLENO:
        nombre_palabras.pop(0)
    while nombre_palabras and nombre_palabras[-1].lower() in _RELLENO:
        nombre_palabras.pop()
    nombre = ' '.join(nombre_palabras).strip(' ,.-')
    if not nombre:
        return None
    nombre = nombre[0].upper() + nombre[1:]
    presupuesto = disponible.presupuesto_de(nombre) or POR_DEFECTO
    # Sin mes dicho, una cosa grande queda para la proxima eleccion: el 26 de
    # diciembre es la de enero.
    if sin_decir and presupuesto == POR_DEFECTO and precio >= disponible.GRANDE:
        mes = mes_de(disponible.proxima_eleccion(hoy))
    return Pedido(nombre, float(precio), mes, presupuesto)


def reservas(compras: list[Compra], mes: str) -> dict[str, float]:
    """Lo que apartan por presupuesto las compras de ese mes sin hacer."""
    salida: dict[str, float] = {}
    for c in compras:
        if c.hecha or c.mes != mes:
            continue
        salida[c.presupuesto] = salida.get(c.presupuesto, 0.0) + c.precio
    return salida


def buscar(compras: list[Compra], texto: str) -> list[Compra]:
    """Las compras sin hacer que nombra «/compre zapatos». Primero las que
    contienen el texto entero; si no, las que comparten alguna palabra."""
    q = _texto.sin_tildes(texto or '').lower().strip()
    if not q:
        return []
    abiertas = [c for c in compras if not c.hecha]
    enteras = [c for c in abiertas if q in _texto.sin_tildes(c.nombre).lower()]
    if enteras:
        return enteras
    palabras = {p for p in q.split() if len(p) >= 3 and p not in _RELLENO}
    return [
        c
        for c in abiertas
        if palabras & set(_texto.sin_tildes(c.nombre).lower().split())
    ]


def nombre_del_mes(mes: str | None) -> str:
    """'2026-12' -> 'Diciembre 2026'."""
    if not mes:
        return 'Sin mes'
    anio, m = mes.split('-')
    return f'{NOMBRES_MES[int(m) - 1].capitalize()} {anio}'


# ------------------------------------------------------------ base y Firefly


def _de_fila(f) -> Compra:
    return Compra(
        f['id'],
        f['nombre'],
        float(f['precio']),
        f['mes'],
        f['presupuesto'],
        bool(f['hecha']),
    )


def de(alm: Almacen, usuario_id: int, con_hechas: bool = True) -> list[Compra]:
    return [_de_fila(f) for f in alm.compras_planeadas(usuario_id, con_hechas)]


def guardar(alm: Almacen, usuario_id: int, p: Pedido) -> int:
    return alm.guardar_compra_planeada(
        usuario_id, p.nombre, p.precio, p.mes, p.presupuesto
    )


@dataclass(frozen=True)
class Idea:
    nombre: str
    objetivo: float
    ahorrado: float


def ideas_de_firefly(excluir: tuple[str, ...] = ()) -> list[Idea]:
    """Las alcancias de Firefly con meta: la lista de deseos que ya existia
    (19 alcancias, todas en cero). Se leen, no se tocan; el fondo de
    emergencia no es un deseo y se excluye por nombre."""
    salida = []
    for a in firefly.alcancias():
        at = a.get('attributes') or {}
        nombre = at.get('name') or ''
        if not nombre or nombre in excluir:
            continue
        with contextlib.suppress(TypeError, ValueError):
            objetivo = float(at.get('target_amount') or 0)
            if objetivo > 0:
                salida.append(
                    Idea(nombre, objetivo, float(at.get('current_amount') or 0))
                )
    return sorted(salida, key=lambda i: i.objetivo)


# ---------------------------------------------------------------- textos


def _p(v: float) -> str:
    return _dinero.formatear(round(v, -3), 'COP')


def _e(v: object) -> str:
    return html.escape(str(v), quote=False)


# Cuantas ideas sin mes mostrar: son 19 alcancias y el mensaje es para leer.
MAX_IDEAS = 8


def texto_planes(
    lista: list[Compra],
    hoy: date,
    libres: dict[str, float] | None = None,
    ideas: list[Idea] | None = None,
) -> str:
    """/planes: las compras por mes, lo que apartan y las ideas sin mes.

    `libres` es lo libre de verdad por presupuesto (ya sin lo apartado), para
    decir junto a cada mes cuanto queda.
    """
    este = mes_de(hoy)
    lineas = ['🎯 <b>Planes</b>']
    por_mes: dict[str | None, list[Compra]] = {}
    for c in lista:
        # Lo hecho de meses pasados ya no es un plan.
        if c.hecha and (c.mes or '') < este:
            continue
        por_mes.setdefault(c.mes, []).append(c)
    if not por_mes:
        lineas.append('Nada planeado todavía.')
    for m, cs in sorted(por_mes.items(), key=lambda p: (p[0] is None, p[0] or '')):
        lineas += ['', f'<b>{nombre_del_mes(m)}</b>']
        for c in cs:
            marca = '✅' if c.hecha else '⬜'
            lineas.append(
                f'{marca} {_e(c.nombre)} — {_p(c.precio)} · '
                f'{disponible.etiqueta(c.presupuesto)}'
            )
        if m == este and libres:
            apartado = reservas(cs, este)
            for nombre, monto in apartado.items():
                lineas.append(
                    f'<i>Apartado en {disponible.etiqueta(nombre)}: {_p(monto)} · libre de verdad '
                    f'{_p(libres.get(nombre, 0))}</i>'
                )
    if ideas:
        lineas += ['', '💡 <b>Sin mes</b> (alcancías de Firefly)']
        for i in ideas[:MAX_IDEAS]:
            lineas.append(f'• {_e(i.nombre)} — {_p(i.objetivo)}')
        if len(ideas) > MAX_IDEAS:
            lineas.append(f'… y {len(ideas) - MAX_IDEAS} más')
    lineas += [
        '',
        '<i>«/quiero audífonos 250k enero» agrega · «/compre audífonos» o el '
        'botón la marca hecha</i>',
    ]
    return '\n'.join(lineas)


def botones_planes(lista: list[Compra], hoy: date) -> list[list[tuple[str, str]]]:
    """Un boton por compra sin hacer de este mes y del siguiente: «ya la
    compre» con un toque. Las de mas adelante no: todavia no se compran."""
    este = mes_de(hoy)
    sig = mes_de(date(hoy.year + (hoy.month == 12), hoy.month % 12 + 1, 1))
    return [
        [(f'✅ {c.nombre[:30]}', f'pc:{c.id}:0')]
        for c in lista
        if not c.hecha and c.mes in (este, sig)
    ][:8]
