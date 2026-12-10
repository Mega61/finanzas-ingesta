package com.mega.plata;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** La API de finanzas-ingesta, por la tailnet. Todo bloqueante: llamar fuera del hilo UI. */
final class Api {
    static final String PREFS = "plata";

    private Api() {}

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static String base(Context c) {
        String u = prefs(c).getString("url", "");
        return u.endsWith("/") ? u : u + "/";
    }

    static boolean configurada(Context c) {
        return !prefs(c).getString("url", "").isEmpty() && !prefs(c).getString("token", "").isEmpty();
    }

    static JSONObject get(Context c, String ruta) throws IOException {
        return pedir(c, "GET", ruta, null);
    }

    static JSONObject post(Context c, String ruta, JSONObject cuerpo) throws IOException {
        return pedir(c, "POST", ruta, cuerpo);
    }

    private static JSONObject pedir(Context c, String metodo, String ruta, JSONObject cuerpo)
            throws IOException {
        HttpURLConnection h = (HttpURLConnection) new URL(base(c) + ruta).openConnection();
        try {
            h.setRequestMethod(metodo);
            h.setConnectTimeout(10_000);
            // /mes le pega a Firefly varias veces cuando la cache esta fria.
            h.setReadTimeout(40_000);
            h.setRequestProperty("Authorization", "Bearer " + prefs(c).getString("token", ""));
            if (cuerpo != null) {
                h.setDoOutput(true);
                h.setRequestProperty("Content-Type", "application/json");
                try (OutputStream o = h.getOutputStream()) {
                    o.write(cuerpo.toString().getBytes(StandardCharsets.UTF_8));
                }
            }
            int codigo = h.getResponseCode();
            InputStream in = codigo < 400 ? h.getInputStream() : h.getErrorStream();
            String texto = leer(in);
            JSONObject j;
            try {
                j = new JSONObject(texto);
            } catch (Exception e) {
                throw new IOException("respuesta rara (" + codigo + ")");
            }
            if (codigo >= 400) throw new IOException(j.optString("error", "error " + codigo));
            return j;
        } finally {
            h.disconnect();
        }
    }

    private static String leer(InputStream in) throws IOException {
        if (in == null) return "";
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        for (int n; (n = in.read(buf)) > 0; ) b.write(buf, 0, n);
        return b.toString(StandardCharsets.UTF_8);
    }

    /** $1.234.567 a la colombiana, sin decimales. */
    static String pesos(double v) {
        String s = String.format(java.util.Locale.ROOT, "%,d", Math.round(Math.abs(v))).replace(',', '.');
        return (v < 0 ? "-$" : "$") + s;
    }
}
