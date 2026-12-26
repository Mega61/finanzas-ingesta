package com.mega.plata;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.HashSet;
import java.util.Set;

/**
 * Cada 15 minutos (lo minimo de Android): trae el resumen para el widget y
 * avisa con una notificacion por cada movimiento nuevo por clasificar, con
 * las categorias mas probables como botones.
 */
public class Refrescar extends JobService {
    static final String CANAL = "clasificar";
    private static final int PERIODICO = 1;
    private static final int YA = 2;
    /** Botones en la notificacion: Android muestra tres; el tercero es "Otra…". */
    private static final int BOTONES = 2;

    static void programar(Context c) {
        JobScheduler js = c.getSystemService(JobScheduler.class);
        ComponentName yo = new ComponentName(c, Refrescar.class);
        if (js.getPendingJob(PERIODICO) == null) {
            js.schedule(new JobInfo.Builder(PERIODICO, yo)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPeriodic(15 * 60 * 1000L)
                    .setPersisted(true)
                    .build());
        }
    }

    static void ahora(Context c) {
        c.getSystemService(JobScheduler.class).schedule(
                new JobInfo.Builder(YA, new ComponentName(c, Refrescar.class))
                        .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                        .build());
    }

    @Override
    public boolean onStartJob(JobParameters params) {
        new Thread(() -> {
            if (params.getJobId() == Fondos.JOB) Fondos.siguiente(getApplicationContext());
            else refrescar(getApplicationContext());
            jobFinished(params, false);
        }, "plata-refrescar").start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return true;
    }

    static void refrescar(Context c) {
        if (!Api.configurada(c)) return;
        SharedPreferences p = Api.prefs(c);
        try {
            JSONObject r = Api.get(c, "resumen.json");
            p.edit().putString("resumen", r.toString())
                    .putLong("resumen_en", System.currentTimeMillis())
                    .remove("error").apply();
        } catch (Exception e) {
            p.edit().putString("error", e.getMessage()).apply();
        }
        PlataWidget.pintarTodos(c);
        try {
            avisar(c, Api.get(c, "pendientes.json").getJSONArray("pendientes"));
        } catch (Exception ignored) {
            // sin red o sin servidor: la proxima vuelta lo intenta otra vez
        }
    }

    /** Una notificacion por movimiento que no se haya avisado antes. */
    static void avisar(Context c, JSONArray lista) throws Exception {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(
                CANAL, "Por clasificar", NotificationManager.IMPORTANCE_DEFAULT));
        SharedPreferences p = Api.prefs(c);
        Set<String> avisados = new HashSet<>(p.getStringSet("avisados", new HashSet<>()));
        Set<String> abiertos = new HashSet<>();
        for (int i = 0; i < lista.length(); i++) {
            JSONObject m = lista.getJSONObject(i);
            String id = String.valueOf(m.getInt("id"));
            abiertos.add(id);
            if (avisados.contains(id)) continue;
            nm.notify(CANAL, m.getInt("id"), notificacion(c, m));
            avisados.add(id);
        }
        // Lo que ya no esta abierto (clasificado aqui, en Telegram o en la
        // pagina) se quita de la barra y del registro.
        for (String id : new HashSet<>(avisados)) {
            if (!abiertos.contains(id)) {
                nm.cancel(CANAL, Integer.parseInt(id));
                avisados.remove(id);
            }
        }
        p.edit().putStringSet("avisados", avisados).apply();
    }

    private static Notification notificacion(Context c, JSONObject m) throws Exception {
        int id = m.getInt("id");
        double valor = m.getDouble("valor");
        String quien = m.optString("contraparte", "");
        if (quien.isEmpty() || "null".equals(quien)) quien = m.optString("descripcion", m.optString("tipo"));

        Notification.Builder b = new Notification.Builder(c, CANAL)
                .setSmallIcon(R.drawable.ic_noti)
                .setContentTitle(Api.pesos(valor) + (valor > 0 ? " entró" : " salió"))
                .setContentText(quien + " · ¿qué fue?")
                .setColor(0xFF7CC4FF)
                .setAutoCancel(true)
                .setContentIntent(abrir(c, id));

        JSONArray ops = m.getJSONArray("opciones");
        for (int i = 0; i < Math.min(BOTONES, ops.length()); i++) {
            String cat = ops.getString(i);
            Intent r = new Intent(c, Responder.class)
                    .putExtra("id", id).putExtra("categoria", cat);
            PendingIntent pi = PendingIntent.getBroadcast(c, id * 10 + i, r,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            b.addAction(new Notification.Action.Builder(null, cat, pi).build());
        }
        b.addAction(new Notification.Action.Builder(null, "Otra…", abrir(c, id)).build());
        return b.build();
    }

    static PendingIntent abrir(Context c, int id) {
        Intent i = new Intent(c, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return PendingIntent.getActivity(c, id, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }
}
