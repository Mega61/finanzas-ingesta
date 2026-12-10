"""El mes de Juan y los sobres de mercado, a Postgres para Metabase.

El dashboard «Control Financiero» decia «Por gastar 5.580.262» y «Disponible
6,4M» el 9 de diciembre, con 2,47M en Bancolombia y 6,3M de arriendo y
Mastercard por pagar el 16. Sumaba topes de presupuesto menos lo gastado y
no sabia nada de lo que ya tiene dueño. Juan dejo de mirarlo.

Lo que de verdad hay ya lo calcula /mes (aplicacion/mes.py): saldo, lo que
entra y sale con fecha, lo libre de verdad por bolsillo y lo que va a Nu.
Aqui no se recalcula nada: se copian esos mismos numeros a tablas del esquema
`finanzas`, y el dashboard los lee tal cual. Si el bot y el dashboard dicen
cosas distintas, es un bug de esta copia.

    mes_resumen   una fila: los numeros de arriba del dashboard
    mes_dia       el saldo de Bancolombia cada dia hasta fin de mes, ya
                  con los traslados a Nu
    mes_evento    lo que entra, lo que sale y lo que va a Nu, con fecha
    mes_bolsillo  tope, gastado, comprometido y libre de cada presupuesto
    mes_plan      las compras planeadas (/planes)
    mercado_sobre los sobres de la quincena (/mercado)

`filas` es puro, para probarlo sin base; `cargar` escribe.
"""

from __future__ import annotations

from datetime import date, datetime

from finanzas.adaptadores import postgres
from finanzas.aplicacion import compras as _compras
from finanzas.aplicacion import disponible as _disp
from finanzas.aplicacion import mes as _mes
from finanzas.aplicacion import sobres as _sobres

TABLAS: dict[str, tuple[str, ...]] = {
    'finanzas.mes_resumen': (
        'actualizado_en',
        'hoy',
        'dias',
        'saldo',
        'punto_bajo',
        'punto_bajo_fecha',
        'libre_vivir',
        'por_dia',
        'libre_antojos',
        'libre_imprevistos',
        'mercado_gastado',
        'mercado_meta',
        'hueco_esencial',
        'sin_cubrir',
        'por_pagar',
        'por_entrar',
        'a_nu',
        'fondo',
        'fondo_meta',
        'fondo_fin_de_mes',
    ),
    'finanzas.mes_dia': ('fecha', 'saldo', 'colchon', 'movimientos'),
    'finanzas.mes_evento': (
        'orden',
        'fecha',
        'que',
        'concepto',
        'monto',
        'estado',
        'nota',
    ),
    'finanzas.mes_bolsillo': (
        'orden',
        'bolsillo',
        'tope',
        'gastado',
        'comprometido',
        'libre',
        'pct_usado',
    ),
    'finanzas.mes_plan': ('nombre', 'precio', 'mes', 'presupuesto', 'estado'),
    'finanzas.mercado_sobre': (
        'orden',
        'sobre',
        'periodo',
        'desde',
        'hasta',
        'tope',
        'gastado',
        'queda',
        'anterior',
        'sin_clasificar',
        'ultima_factura',
    ),
}

# El orden en que se leen los bolsillos: primero lo que se gasta a diario.
ORDEN_BOLSILLOS = (
    _disp.DIARIO,
    _disp.ANTOJOS,
    _disp.IMPREVISTOS,
    _disp.ESENCIAL,
    'Costos Financieros',
)

QUE = {'ingreso': 'Entra', 'tarjeta': 'Sale', 'cuenta': 'Sale'}


def _estado(e: _mes.Evento, hoy: date) -> str:
    if e.hecho:
        return 'recibido' if e.tipo == 'ingreso' else 'pagado'
    return 'pendiente' if e.fecha >= hoy else 'atrasado'


def _dias(x: _mes.Mes) -> list[tuple]:
    """El saldo de cada dia con los traslados a Nu ya hechos: es lo que va a
    quedar en la cuenta si se sigue el plan, no lo que quedaria sin moverlo."""
    s = _mes.serie(x.hoy, x.saldo, x.eventos)
    fin = max(s) if s else x.hoy
    pendientes = [e for e in x.eventos if not e.hecho]
    salida, movido = [], 0.0
    for d in sorted(s):
        movido += sum(t.monto for t in x.traslados if t.fecha == d)
        que = [e.concepto for e in pendientes if max(e.fecha, x.hoy) == d]
        que += [f'→ Nu {t.motivo}' for t in x.traslados if t.fecha == d and t.monto]
        piso = x.modelo.colchon_fin_de_mes if d == fin else x.modelo.colchon_quincena
        salida.append((d, round(s[d] - movido), piso, ' · '.join(que) or None))
    return salida


def filas(
    x: _mes.Mes, sobres: _sobres.Sobres | None, ahora: datetime
) -> dict[str, list[tuple]]:
    """Las filas de cada tabla. Los montos van en pesos redondos."""
    d, hoy = x.disponible, x.hoy
    dias = _dias(x)
    bajo = min(dias, key=lambda r: r[1]) if dias else (hoy, round(x.saldo))
    pendientes = [e for e in x.eventos if not e.hecho]
    fondo_fin = x.fondo + x.a_nu()
    resumen = (
        ahora,
        hoy,
        d.dias,
        round(x.saldo),
        bajo[1],
        bajo[0],
        round(d.libre(_disp.DIARIO)),
        round(d.por_dia()),
        round(d.libre(_disp.ANTOJOS)),
        round(d.libre(_disp.IMPREVISTOS)),
        round(d.mercado_gastado),
        round(d.mercado_gastado + d.mercado_falta),
        round(d.hueco),
        round(d.sin_cubrir),
        round(-sum(e.monto for e in pendientes if e.monto < 0)),
        round(sum(e.monto for e in pendientes if e.monto > 0)),
        round(x.a_nu()),
        round(x.fondo),
        round(x.modelo.objetivo_fondo),
        round(fondo_fin),
    )

    eventos = [
        (
            0,
            e.fecha,
            QUE.get(e.tipo, 'Sale'),
            e.concepto,
            round(e.monto),
            _estado(e, hoy),
            e.nota or None,
        )
        for e in x.eventos
    ]
    eventos += [
        (
            0,
            t.fecha,
            'A Nu',
            f'A Nu ({t.motivo})',
            round(-t.monto),
            'pendiente',
            None if t.monto else 'nada: se va en pagos',
        )
        for t in x.traslados
    ]
    eventos.sort(key=lambda r: (r[1], {'Entra': 0, 'Sale': 1}.get(r[2], 2), r[4]))
    eventos = [(i, *r[1:]) for i, r in enumerate(eventos, 1)]

    nombres = [n for n in ORDEN_BOLSILLOS if n in d.bolsillos]
    nombres += sorted(n for n in d.bolsillos if n not in nombres)
    bolsillos = []
    for i, n in enumerate(nombres, 1):
        b = d.bolsillos[n]
        comprometido = b.apartado + b.reservado + b.prestado
        bolsillos.append(
            (
                i,
                n,
                round(b.limite),
                round(b.gastado),
                round(comprometido),
                # Esencial queda en 0, no en negativo: su hueco ya lo tapo
                # el aporte de Mariana o Imprevistos (disponible.calcular).
                round(d.libre(n)),
                round(b.usado * 100) if b.limite else None,
            )
        )

    mes_hoy = _compras.mes_de(hoy)
    planes = [
        (
            c.nombre,
            round(c.precio),
            c.mes,
            c.presupuesto,
            'comprado' if c.hecha else ('este mes' if c.mes == mes_hoy else 'después'),
        )
        for c in x.compras
        if not c.hecha or c.mes == mes_hoy
    ]

    sobre_filas = []
    if sobres is not None:
        for i, s in enumerate(sobres.sobres, 1):
            sobre_filas.append(
                (
                    i,
                    f'{s.definicion.emoji} {s.definicion.nombre}',
                    s.definicion.periodo,
                    s.desde,
                    s.hasta,
                    round(s.limite),
                    round(s.gastado),
                    round(s.queda),
                    round(s.anterior),
                    s.sin_clasificar,
                    sobres.ultima_factura,
                )
            )

    return {
        'finanzas.mes_resumen': [resumen],
        'finanzas.mes_dia': dias,
        'finanzas.mes_evento': eventos,
        'finanzas.mes_bolsillo': bolsillos,
        'finanzas.mes_plan': planes,
        'finanzas.mercado_sobre': sobre_filas,
    }


def cargar(x: _mes.Mes, sobres: _sobres.Sobres | None, ahora: datetime) -> dict:
    """Escribe las tablas. Cada una entera o nada (postgres.cargar)."""
    cuenta = {}
    for tabla, datos in filas(x, sobres, ahora).items():
        if tabla == 'finanzas.mercado_sobre' and sobres is None:
            continue  # sin facturas no se borra lo que habia
        cuenta[tabla] = postgres.cargar(tabla, TABLAS[tabla], datos)
    return cuenta
