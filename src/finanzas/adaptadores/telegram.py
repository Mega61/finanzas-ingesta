"""La API de Telegram, cruda. Solo transporte: aqui no hay nada de finanzas.

`call` desenvuelve el campo `result` de la respuesta, asi que todo lo de este
modulo devuelve el objeto de Telegram DIRECTO. Escribir `r['result']['...']`
sobre lo que devuelve `enviar` no da error: da None en silencio. Congelado en
tests/unidad/test_telegram_contrato.py, que existe porque ya paso dos veces.
"""

from __future__ import annotations

import io
import json
import os
import re
import urllib.error
import urllib.request
import uuid
from typing import Any

from finanzas import config, registro

API = 'https://api.telegram.org'
OFFSET = os.path.join(config.DATOS, 'telegram_offset')

# Una fila de botones: (texto que se ve, dato que viaja en el callback).
Boton = tuple[str, str]
Botones = list[list[Boton]]


class TelegramError(Exception):
    pass


def _token() -> str:
    tok = config.get('TELEGRAM_TOKEN')
    if not tok:
        raise TelegramError('falta TELEGRAM_TOKEN')
    return tok


def call(metodo: str, payload: dict[str, Any] | None = None, timeout: int = 60) -> Any:
    """Devuelve el `result` ya desenvuelto, o levanta TelegramError."""
    url = f'{API}/bot{_token()}/{metodo}'
    datos = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(url, data=datos, method='POST' if datos else 'GET')
    if datos:
        req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as ex:
        cuerpo = ex.read().decode('utf-8', 'replace')
        raise TelegramError(f'HTTP {ex.code} en {metodo}: {cuerpo[:300]}') from None
    if not res.get('ok'):
        raise TelegramError(f'{metodo}: {res.get("description")}')
    return res.get('result')


def yo() -> dict[str, Any]:
    return call('getMe')


# ------------------------------------------------------------------- offset
# El offset dice hasta que update ya se proceso. Se guarda en disco para que
# reiniciar el contenedor no reprocese respuestas viejas.


def leer_offset() -> int:
    try:
        with open(OFFSET, encoding='utf-8') as fh:
            return int(fh.read().strip())
    except (OSError, ValueError):
        return 0


def guardar_offset(v: int) -> None:
    os.makedirs(os.path.dirname(OFFSET) or '.', exist_ok=True)
    with open(OFFSET, 'w', encoding='utf-8') as fh:
        fh.write(str(v))


def updates(espera: int = 30) -> list[dict[str, Any]]:
    """Long polling. Devuelve la lista y avanza el offset.

    Solo puede haber UN consumidor de getUpdates por bot: con dos, Telegram
    responde HTTP 409 para siempre. Por eso el servicio corre un unico proceso.
    """
    off = leer_offset()
    payload: dict[str, Any] = {
        'timeout': espera,
        'allowed_updates': ['message', 'callback_query'],
    }
    if off:
        payload['offset'] = off
    res = call('getUpdates', payload, timeout=espera + 20) or []
    if res:
        guardar_offset(max(u['update_id'] for u in res) + 1)
    return res


# ------------------------------------------------------------------ enviar


def enviar(
    chat_id: str | int, texto: str, botones: Botones | None = None, modo: str = 'HTML'
) -> dict[str, Any]:
    """Devuelve el mensaje creado: `{'message_id': ..., ...}`, sin sobre.

    Los recortes no son cosmeticos: la API rechaza el mensaje COMPLETO si el
    texto pasa de 4096 caracteres o si algun `callback_data` pasa de 64 bytes.
    Por eso en el callback viaja el INDICE de la opcion y no su texto.
    """
    payload: dict[str, Any] = {
        'chat_id': str(chat_id),
        'text': texto[:4096],
        'parse_mode': modo,
        'disable_web_page_preview': True,
    }
    _poner_botones(payload, botones)
    return _con_respaldo_plano('sendMessage', payload)


# El pie de una foto se corta aqui; un mensaje de texto aguanta 4096.
TOPE_PIE_DE_FOTO = 1024


def enviar_foto(
    chat_id: str | int, png: bytes, pie: str = '', modo: str = 'HTML'
) -> dict[str, Any]:
    """Manda una imagen con su pie de foto.

    sendPhoto no acepta la imagen en JSON: va como multipart/form-data, que
    urllib no arma solo. Si el pie no cabe, la foto va sola y el texto detras,
    como mensaje aparte: recortarlo dejaria la conclusion -- que va al final --
    por fuera.
    """
    caben = len(pie) <= TOPE_PIE_DE_FOTO
    campos = {'chat_id': str(chat_id)}
    if pie and caben:
        campos.update(caption=pie, parse_mode=modo)
    frontera = f'----finanzas{uuid.uuid4().hex}'
    cuerpo = io.BytesIO()
    for nombre, valor in campos.items():
        cuerpo.write(
            f'--{frontera}\r\nContent-Disposition: form-data; name="{nombre}"'
            f'\r\n\r\n{valor}\r\n'.encode()
        )
    cuerpo.write(
        f'--{frontera}\r\nContent-Disposition: form-data; name="photo"; '
        f'filename="tablero.png"\r\nContent-Type: image/png\r\n\r\n'.encode()
    )
    cuerpo.write(png)
    cuerpo.write(f'\r\n--{frontera}--\r\n'.encode())
    req = urllib.request.Request(
        f'{API}/bot{_token()}/sendPhoto', data=cuerpo.getvalue(), method='POST'
    )
    req.add_header('Content-Type', f'multipart/form-data; boundary={frontera}')
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as ex:
        detalle = ex.read().decode('utf-8', 'replace')
        raise TelegramError(f'HTTP {ex.code} en sendPhoto: {detalle[:300]}') from None
    if not res.get('ok'):
        raise TelegramError(f'sendPhoto: {res.get("description")}')
    if pie and not caben:
        enviar(chat_id, pie, modo=modo)
    return res.get('result')


def _poner_botones(payload: dict[str, Any], botones: Botones | None) -> None:
    """El teclado, si hay. Aparte porque `editar` lo necesita igual."""
    if botones:
        payload['reply_markup'] = {
            'inline_keyboard': [
                [{'text': t[:64], 'callback_data': d[:64]} for t, d in fila]
                for fila in botones
            ]
        }


def editar(
    chat_id: str | int,
    message_id: int,
    texto: str,
    botones: Botones | None = None,
    modo: str = 'HTML',
) -> dict[str, Any]:
    """Se usa para reemplazar la pregunta por la respuesta: deja el chat
    limpio en vez de una fila de preguntas ya contestadas.

    Lleva botones, y el orden de los parametros es el MISMO que en `enviar` a
    proposito. No los llevaba, y dos sitios le pasaban la botonera de cuarto
    argumento posicional -- donde iba el modo -- asi que Telegram contestaba
    «unsupported parse_mode» y reventaba el manejador. Era el paso de elegir el
    grupo de un producto: se tocaba «Alimentacion» y el bot no hacia nada.
    """
    payload: dict[str, Any] = {
        'chat_id': str(chat_id),
        'message_id': message_id,
        'text': texto[:4096],
        'parse_mode': modo,
        'disable_web_page_preview': True,
    }
    _poner_botones(payload, botones)
    return _con_respaldo_plano('editMessageText', payload)


def _con_respaldo_plano(metodo: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Si el HTML no le gusta a Telegram, se manda el mismo texto SIN formato.

    Telegram rechaza el mensaje COMPLETO cuando el HTML esta mal, y el bot se
    queda mudo. Y el HTML se rompe con cosas de todos los dias: un comercio que
    se llame «Cafe & Bar <3» -- que ademas queda guardado en Firefly, asi que a
    partir de ahi TODA pantalla que lo muestre queda irrenderizable -- o el
    recorte a 4096 cortando por la mitad una etiqueta `<i>`.

    Escapar en el origen sigue siendo lo correcto y se hace; esto es la red
    debajo. Un mensaje feo se lee; uno que no llega, no.
    """
    try:
        return call(metodo, payload)
    except TelegramError as ex:
        if 'parse' not in str(ex).lower() and 'entit' not in str(ex).lower():
            raise
        registro.aviso(f'HTML rechazado por Telegram, lo mando plano: {str(ex)[:120]}')
        plano = dict(payload)
        plano.pop('parse_mode', None)
        plano['text'] = _sin_etiquetas(plano.get('text') or '')
        return call(metodo, plano)


def _sin_etiquetas(texto: str) -> str:
    """Quita el marcado para el respaldo plano. No es un saneador de HTML:
    es para que no se vean `<b>` sueltos en un mensaje ya rechazado."""
    limpio = re.sub(r'</?[a-zA-Z][^>]*>', '', texto)
    return (
        limpio.replace('&lt;', '<')
        .replace('&gt;', '>')
        .replace('&quot;', '"')
        .replace('&amp;', '&')
    )


# Una nota de voz de un minuto pesa unos 100 KB. Esto es el techo de la API de
# bots (20 MB) y ademas un freno: nadie cuenta un gasto en un audio de una hora.
TOPE_DESCARGA = 20 * 1024 * 1024


def descargar(file_id: str) -> bytes:
    """El archivo de un mensaje (una nota de voz), en bytes.

    Dos pasos: getFile da la ruta, y el archivo se baja de /file/bot<token>/.
    La URL lleva el token: nunca se registra.
    """
    info = call('getFile', {'file_id': file_id}) or {}
    ruta = info.get('file_path')
    if not ruta:
        raise TelegramError('getFile no devolvio la ruta del archivo')
    if (info.get('file_size') or 0) > TOPE_DESCARGA:
        raise TelegramError('el archivo es demasiado grande')
    url = f'{API}/file/bot{_token()}/{ruta}'
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            datos = r.read(TOPE_DESCARGA + 1)
    except urllib.error.HTTPError as ex:
        raise TelegramError(f'HTTP {ex.code} bajando el archivo') from None
    if len(datos) > TOPE_DESCARGA:
        raise TelegramError('el archivo es demasiado grande')
    return datos


def responder_callback(callback_id: str, texto: str | None = None) -> Any:
    """Hay que llamarlo SIEMPRE, incluso cuando no se entendio el boton:
    Telegram deja el botoncito girando hasta que se contesta el callback."""
    payload: dict[str, Any] = {'callback_query_id': callback_id}
    if texto:
        payload['text'] = texto[:200]
    return call('answerCallbackQuery', payload)


def borrar_comandos() -> Any:
    return call('deleteMyCommands')


def poner_comandos(
    comandos: list[tuple[str, str]], chat: str | int | None = None
) -> Any:
    """El menu que Telegram muestra al escribir «/».

    La lista llega de afuera a proposito: aqui habia una copia escrita a mano
    con cuatro de los siete comandos, o sea una tercera lista para
    desincronizarse. El duenio de esa informacion es el bot, no el transporte.

    Con `chat`, el menu es solo para ese chat (scope de Telegram): Juan ve
    cuatro comandos y los demas chats siguen con el de siempre.
    """
    payload: dict[str, Any] = {
        'commands': [
            {'command': c.lstrip('/'), 'description': d[:256]} for c, d in comandos
        ]
    }
    if chat is not None:
        payload['scope'] = {'type': 'chat', 'chat_id': str(chat)}
    return call('setMyCommands', payload)
