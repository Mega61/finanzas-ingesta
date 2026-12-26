package com.mega.plata;

import android.app.Activity;
import android.os.Bundle;
import android.widget.Toast;

/** El atajo "Siguiente fondo" (mantener presionado el icono de Plata). Sin pantalla. */
public class SiguienteFondo extends Activity {
    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        if (getIntent().hasExtra("horas")) {
            Api.prefs(this).edit().putInt("fondos_horas", getIntent().getIntExtra("horas", 3)).apply();
        }
        Fondos.programar(this);
        android.content.Context app = getApplicationContext();
        new Thread(() -> {
            String msg = Fondos.siguiente(app);
            new android.os.Handler(android.os.Looper.getMainLooper())
                    .post(() -> Toast.makeText(app, msg, Toast.LENGTH_SHORT).show());
        }, "plata-fondo").start();
        finish();
    }
}
