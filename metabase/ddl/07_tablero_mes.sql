-- El mes de Juan, como lo calcula /mes. Las llena el bot cada 15 minutos
-- (aplicacion/tablero_pg.py); el dashboard «Control Financiero» solo las lee.
-- Aqui no hay logica: si un numero esta mal, el error esta en mes.py o en la
-- copia, no en una vista.

CREATE TABLE IF NOT EXISTS finanzas.mes_resumen (
  actualizado_en    timestamptz NOT NULL,
  hoy               date        NOT NULL,
  dias              integer,
  saldo             numeric,
  punto_bajo        numeric,
  punto_bajo_fecha  date,
  libre_vivir       numeric,
  por_dia           numeric,
  libre_antojos     numeric,
  libre_imprevistos numeric,
  mercado_gastado   numeric,
  mercado_meta      numeric,
  hueco_esencial    numeric,
  sin_cubrir        numeric,
  por_pagar         numeric,
  por_entrar        numeric,
  a_nu              numeric,
  fondo             numeric,
  fondo_meta        numeric,
  fondo_fin_de_mes  numeric
);

CREATE TABLE IF NOT EXISTS finanzas.mes_dia (
  fecha       date    NOT NULL,
  saldo       numeric NOT NULL,
  colchon     numeric,
  movimientos text
);

CREATE TABLE IF NOT EXISTS finanzas.mes_evento (
  orden    integer NOT NULL,
  fecha    date    NOT NULL,
  que      text    NOT NULL,
  concepto text    NOT NULL,
  monto    numeric NOT NULL,
  estado   text    NOT NULL,
  nota     text
);

CREATE TABLE IF NOT EXISTS finanzas.mes_bolsillo (
  orden        integer NOT NULL,
  bolsillo     text    NOT NULL,
  tope         numeric,
  gastado      numeric,
  comprometido numeric,
  libre        numeric,
  pct_usado    integer
);

CREATE TABLE IF NOT EXISTS finanzas.mes_plan (
  nombre      text NOT NULL,
  precio      numeric,
  mes         text,
  presupuesto text,
  estado      text
);

CREATE TABLE IF NOT EXISTS finanzas.mercado_sobre (
  orden          integer NOT NULL,
  sobre          text    NOT NULL,
  periodo        text,
  desde          date,
  hasta          date,
  tope           numeric,
  gastado        numeric,
  queda          numeric,
  anterior       numeric,
  sin_clasificar integer,
  ultima_factura date
);
