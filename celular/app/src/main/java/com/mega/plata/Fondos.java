package com.mega.plata;

import android.app.WallpaperManager;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.ContentUris;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.ImageDecoder;
import android.graphics.Rect;
import android.net.Uri;
import android.provider.MediaStore;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Fondo de pantalla de INICIO rotando con las fotos del album "Fondos"
 * (Pictures/Fondos). La pantalla de bloqueo no se toca: ahi van los videos.
 *
 * Baraja el album y lo recorre entero antes de repetir. Las fotos se recortan
 * al centro con la proporcion de la pantalla, asi el launcher no las estira.
 */
final class Fondos {
    static final int JOB = 3;
    static final String CARPETA = "Pictures/Fondos/";
    private static final int HORAS_POR_DEFECTO = 3;

    private Fondos() {}

    static void programar(Context c) {
        JobScheduler js = c.getSystemService(JobScheduler.class);
        long cada = horas(c) * 3_600_000L;
        JobInfo actual = js.getPendingJob(JOB);
        if (actual != null && actual.getIntervalMillis() == cada) return;
        js.schedule(new JobInfo.Builder(JOB, new ComponentName(c, Refrescar.class))
                .setPeriodic(cada)
                .setPersisted(true)
                .build());
    }

    static int horas(Context c) {
        return Api.prefs(c).getInt("fondos_horas", HORAS_POR_DEFECTO);
    }

    /** Pone la siguiente foto. Devuelve un mensaje corto para mostrar. */
    static String siguiente(Context c) {
        List<Long> fotos = fotos(c);
        if (fotos.isEmpty()) return "El álbum Fondos está vacío";
        SharedPreferences p = Api.prefs(c);

        // La cola guardada, sin las fotos que ya no estan en el album.
        List<Long> cola = new ArrayList<>();
        for (String s : p.getString("fondos_cola", "").split(",")) {
            if (s.isEmpty()) continue;
            long id = Long.parseLong(s);
            if (fotos.contains(id)) cola.add(id);
        }
        if (cola.isEmpty()) {
            cola.addAll(fotos);
            Collections.shuffle(cola);
            // Que la primera de la nueva vuelta no sea la que ya esta puesta.
            long ultima = p.getLong("fondos_ultima", -1);
            if (cola.size() > 1 && cola.get(0) == ultima) Collections.swap(cola, 0, cola.size() - 1);
        }
        long id = cola.remove(0);
        try {
            poner(c, ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id));
        } catch (Exception e) {
            return "No se pudo poner el fondo: " + e.getMessage();
        } finally {
            StringBuilder sb = new StringBuilder();
            for (long x : cola) sb.append(sb.length() > 0 ? "," : "").append(x);
            p.edit().putString("fondos_cola", sb.toString()).putLong("fondos_ultima", id).apply();
        }
        return "Fondo cambiado (" + (fotos.size() - cola.size()) + "/" + fotos.size() + ")";
    }

    private static List<Long> fotos(Context c) {
        List<Long> ids = new ArrayList<>();
        try (Cursor cur = c.getContentResolver().query(
                MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                new String[]{MediaStore.Images.Media._ID},
                MediaStore.Images.Media.RELATIVE_PATH + " = ?",
                new String[]{CARPETA},
                MediaStore.Images.Media.DATE_ADDED)) {
            if (cur != null) while (cur.moveToNext()) ids.add(cur.getLong(0));
        }
        return ids;
    }

    private static void poner(Context c, Uri uri) throws Exception {
        Rect pantalla = c.getSystemService(android.view.WindowManager.class)
                .getMaximumWindowMetrics().getBounds();
        int w = Math.min(pantalla.width(), pantalla.height());
        int h = Math.max(pantalla.width(), pantalla.height());

        // ImageDecoder aplica la orientacion EXIF y decodifica ya reducida.
        Bitmap foto = ImageDecoder.decodeBitmap(ImageDecoder.createSource(c.getContentResolver(), uri),
                (dec, info, src) -> {
                    int iw = info.getSize().getWidth(), ih = info.getSize().getHeight();
                    double esc = Math.max((double) w / iw, (double) h / ih);
                    if (esc < 1) dec.setTargetSize((int) Math.ceil(iw * esc), (int) Math.ceil(ih * esc));
                    dec.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE);
                });

        // Recorte al centro con la proporcion de la pantalla.
        double esc = Math.max((double) w / foto.getWidth(), (double) h / foto.getHeight());
        int cw = (int) Math.round(w / esc), ch = (int) Math.round(h / esc);
        int x = (foto.getWidth() - cw) / 2, y = (foto.getHeight() - ch) / 2;
        Bitmap recorte = Bitmap.createBitmap(foto, Math.max(0, x), Math.max(0, y),
                Math.min(cw, foto.getWidth()), Math.min(ch, foto.getHeight()));
        Bitmap lista = Bitmap.createScaledBitmap(recorte, w, h, true);

        WallpaperManager.getInstance(c).setBitmap(lista, null, true, WallpaperManager.FLAG_SYSTEM);
    }
}
