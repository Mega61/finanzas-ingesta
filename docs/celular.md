# El celular: widget, notificaciones y clasificar

La app **Plata** (`celular/`) le habla a la API del servicio (`entrada/api.py`)
por la tailnet. Nada queda en internet ni en la LAN.

```
celular ──tailnet/HTTPS──▶ tailscale serve :8787 ──▶ 127.0.0.1:8787 ──▶ finanzas_ingesta
```

- **Widget** (4×2): saldo Bancolombia, libre de Vivir, por día, Antojos, y un
  chip con cuántos movimientos faltan por clasificar. Toca → abre la app.
- **Notificación** por cada transferencia nueva sin identificar, con las dos
  categorías más probables como botones y «Otra…» que abre la app.
- **La app**: la página de clasificar de la API en un WebView.

Cada respuesta pasa por `bot.aplicar_respuesta`, igual que el botón de
Telegram: aprende la regla y publica o corrige en Firefly.

## Puesta en marcha (una vez)

1. Portainer → stack de la ingesta → variable `API_TOKEN` (sacar una con
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`) y redeploy.
   El stack publica `127.0.0.1:8787` solamente.
2. En el servidor, una vez:
   `sudo tailscale serve --bg --https=8787 http://127.0.0.1:8787`
   (queda guardado; sobrevive reinicios).
3. Compilar e instalar (Gradle 9.5 o menor: AGP 8.12 no corre en 9.6+):
   ```bash
   cd celular && gradle assembleRelease
   adb install -r app/build/outputs/apk/release/app-release.apk
   adb shell pm grant com.mega.plata android.permission.POST_NOTIFICATIONS
   adb shell am start -n com.mega.plata/.MainActivity \
     --es url https://ubuntu-main-server.tail4a1839.ts.net:8787/ --es token "$API_TOKEN"
   ```
4. En el celular: Tailscale conectado con «VPN siempre activa».

## Probar

```bash
curl -H "Authorization: Bearer $API_TOKEN" \
  https://ubuntu-main-server.tail4a1839.ts.net:8787/resumen.json
```
