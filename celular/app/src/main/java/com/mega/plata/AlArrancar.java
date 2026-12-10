package com.mega.plata;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Despues de reiniciar o actualizar la app, el refresco vuelve a quedar programado. */
public class AlArrancar extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        Refrescar.programar(c);
        Refrescar.ahora(c);
        Fondos.programar(c);
    }
}
