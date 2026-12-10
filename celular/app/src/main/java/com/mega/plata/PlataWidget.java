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

/** El widget: saldo, lo libre de Vivir, por dia, y cuanto falta por clasificar. */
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
            v.setTextViewText(R.id.saldo, "—");
            v.setTextViewText(R.id.pie, "Abre Plata para configurarla");
            return v;
        }
        if (guardado == null) {
            v.setTextViewText(R.id.saldo, "…");
            v.setTextViewText(R.id.pie, error != null ? "sin conexión · " + error : "cargando");
            return v;
        }
        try {
            JSONObject r = new JSONObject(guardado);
            v.setTextViewText(R.id.saldo, Api.pesos(r.optDouble("saldo")));
            v.setTextViewText(R.id.vivir, Api.pesos(r.optDouble("libre_vivir")));
            v.setTextViewText(R.id.por_dia, Api.pesos(r.optDouble("por_dia")) + " /día · " + r.optInt("dias") + " d");
            v.setTextViewText(R.id.antojos, Api.pesos(r.optDouble("libre_antojos")));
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
}
