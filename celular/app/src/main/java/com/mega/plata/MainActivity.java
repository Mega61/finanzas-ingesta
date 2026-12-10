package com.mega.plata;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.view.Gravity;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.TextView;

/**
 * La pagina de clasificar de la API, a pantalla completa.
 *
 * La configuracion llega una vez por adb:
 *   am start -n com.mega.plata/.MainActivity --es url https://... --es token ...
 */
public class MainActivity extends Activity {
    private WebView web;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().setStatusBarColor(0xFF0E1116);
        getWindow().setNavigationBarColor(0xFF0E1116);
        configurar(getIntent());

        if (!Api.configurada(this)) {
            TextView t = new TextView(this);
            t.setText("Plata no está configurada.\nSe configura desde el PC por adb.");
            t.setTextColor(Color.WHITE);
            t.setGravity(Gravity.CENTER);
            t.setBackgroundColor(0xFF0E1116);
            setContentView(t);
            return;
        }
        web = new WebView(this);
        web.setBackgroundColor(0xFF0E1116);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.setWebViewClient(new WebViewClient());
        setContentView(web);
        // El token va en la URL solo para que la pagina lo guarde; ella misma
        // lo borra de la barra.
        web.loadUrl(Api.base(this) + "?t=" + Api.prefs(this).getString("token", ""));
        Refrescar.programar(this);
        Fondos.programar(this);
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        if (configurar(i)) recreate();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.evaluateJavascript("document.dispatchEvent(new Event('visibilitychange'))", null);
    }

    @Override
    protected void onPause() {
        super.onPause();
        // Lo que se clasifico aqui se refleja enseguida en el widget y en la barra.
        if (Api.configurada(this)) Refrescar.ahora(this);
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    private boolean configurar(Intent i) {
        if (i == null || i.getStringExtra("url") == null) return false;
        Api.prefs(this).edit()
                .putString("url", i.getStringExtra("url"))
                .putString("token", i.getStringExtra("token"))
                .remove("resumen").apply();
        return true;
    }
}
