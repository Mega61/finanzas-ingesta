package com.mega.plata;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.view.View;
import android.widget.RemoteViews;

import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/** El widget: lo que queda de los dos bolsillos, lo proximo que se paga y lo que falta por clasificar. */
public class PlataWidget extends AppWidgetProvider {

    @Override
    public void onUpdate(Context c, AppWidgetManager m, int[] ids) {
        pintarTodos(c);
        Refrescar.programar(c);
        Refrescar.ahora(c);
    }

    static void pintarTodos(Context c) {
        AppWidgetManager m = AppWidgetManager.getInstance(c);
        int[] ids = m.getAppWidgetIds(new ComponentName(c, PlataWidget.class));
        for (int id : ids) m.updateAppWidget(id, vista(c));
    }

    private static RemoteViews vista(Context c) {
        RemoteViews v = new RemoteViews(c.getPackageName(), R.layout.widget);
        Intent abrir = new Intent(c, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        v.setOnClickPendingIntent(R.id.raiz, PendingIntent.getActivity(c, 0, abrir,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));

        String guardado = Api.prefs(c).getString("resumen", null);
        String error = Api.prefs(c).getString("error", null);
        if (!Api.configurada(c)) {
            v.setTextViewText(R.id.vivir, "—");
            v.setTextViewText(R.id.pie, "Abre Plata para configurarla");
            return v;
        }
        if (guardado == null) {
            v.setTextViewText(R.id.vivir, "…");
            v.setTextViewText(R.id.pie, error != null ? "sin conexión · " + error : "cargando");
            return v;
        }
        try {
            JSONObject r = new JSONObject(guardado);
            bolsillo(v, r.optJSONObject("vivir"), R.id.vivir, R.id.vivir_barra);
            bolsillo(v, r.optJSONObject("grandes"), R.id.grandes, R.id.grandes_barra);
            JSONObject p = r.optJSONObject("proximo");
            v.setTextViewText(R.id.proximo, p == null ? "" : p.optString("concepto") + " "
                    + Api.pesos(p.optDouble("monto")) + " · " + corta(p.optString("fecha")));
            int n = r.optInt("pendientes");
            v.setViewVisibility(R.id.chip, n > 0 ? View.VISIBLE : View.GONE);
            v.setTextViewText(R.id.chip, n + " por clasificar");
            String hora = new SimpleDateFormat("h:mm a", Locale.getDefault())
                    .format(new Date(Api.prefs(c).getLong("resumen_en", 0)));
            v.setTextViewText(R.id.pie, (error != null ? "⚠ sin conexión · " : "") + "a las " + hora);
        } catch (Exception e) {
            v.setTextViewText(R.id.pie, "datos raros");
        }
        return v;
    }

    /** El monto que queda y la barra de lo gastado; en rojo no hay: llena ya lo dice. */
    private static void bolsillo(RemoteViews v, JSONObject b, int texto, int barra) {
        if (b == null) {
            v.setTextViewText(texto, "—");
            return;
        }
        double meta = b.optDouble("meta", 0), libre = b.optDouble("libre", 0);
        v.setTextViewText(texto, Api.pesos(libre));
        int usado = meta > 0 ? (int) Math.round(100 * (meta - libre) / meta) : 0;
        v.setProgressBar(barra, 100, Math.max(0, Math.min(100, usado)), false);
    }

    /** 2027-01-02 → 2 ene. */
    private static String corta(String iso) {
        String[] meses = {"ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"};
        try {
            String[] x = iso.split("-");
            return Integer.parseInt(x[2]) + " " + meses[Integer.parseInt(x[1]) - 1];
        } catch (Exception e) {
            return iso;
        }
    }
}
