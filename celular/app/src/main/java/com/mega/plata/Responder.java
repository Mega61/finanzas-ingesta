package com.mega.plata;

import android.app.NotificationManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.widget.Toast;

import org.json.JSONObject;

/** El boton de categoria de la notificacion: contesta sin abrir nada. */
public class Responder extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        int id = i.getIntExtra("id", -1);
        String cat = i.getStringExtra("categoria");
        PendingResult pr = goAsync();
        Context app = c.getApplicationContext();
        new Thread(() -> {
            String msg;
            try {
                Api.post(app, "pendientes/" + id, new JSONObject().put("categoria", cat));
                app.getSystemService(NotificationManager.class).cancel(Refrescar.CANAL, id);
                msg = "✓ " + cat;
            } catch (Exception e) {
                msg = "✗ " + e.getMessage();
            }
            String fin = msg;
            new android.os.Handler(android.os.Looper.getMainLooper())
                    .post(() -> Toast.makeText(app, fin, Toast.LENGTH_SHORT).show());
            Refrescar.refrescar(app);
            pr.finish();
        }, "plata-responder").start();
    }
}
