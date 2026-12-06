-- 009 · Las compras que se planean, y los avisos que ya salieron.
--
-- Juan sentia que vivia al dia: el bot decia cuanto «quedaba» en Antojos sin
-- descontar los regalos de diciembre que ya tenia pensados. Una compra
-- planeada aparta su precio en el presupuesto de su mes (ver
-- aplicacion/disponible.py) hasta que se marca hecha.
CREATE TABLE IF NOT EXISTS compras_planeadas (
  id           INTEGER PRIMARY KEY,
  usuario_id   INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  nombre       TEXT NOT NULL,
  precio       REAL NOT NULL,
  mes          TEXT,                   -- 'YYYY-MM'; NULL = sin mes, una idea
  presupuesto  TEXT NOT NULL,          -- de que bolsillo sale
  hecha        INTEGER NOT NULL DEFAULT 0,
  hecha_en     TEXT,
  creado_en    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_compras_planeadas_usuario
  ON compras_planeadas (usuario_id, hecha, mes);

-- Cada aviso automatico sale una vez: el recordatorio de la VISA el dia 2, la
-- alerta de Antojos al 80% una vez en el mes. La clave dice cual y de cuando
-- («visa:2026-12-02», «bolsillo:2026-12:Antojos:80»). Vive en la base y no en
-- memoria: un reinicio del contenedor a mediodia repetia el mensaje.
CREATE TABLE IF NOT EXISTS avisos_enviados (
  usuario_id  INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
  clave       TEXT NOT NULL,
  creado_en   TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (usuario_id, clave)
);

-- Los regalos de diciembre de 2026 para Mariana, que Juan ya tenia pensados
-- (acordado el 2026-12-05). Solo si Juan ya existe: en una base nueva no hay
-- a quien ponerselos, y no se repiten si la migracion se reaplica a mano.
INSERT INTO compras_planeadas (usuario_id, nombre, precio, mes, presupuesto)
SELECT u.id, x.nombre, x.precio, '2026-12', 'Antojos'
FROM usuarios u
JOIN (SELECT 'Zapatos para Mariana' AS nombre, 150000 AS precio
      UNION ALL SELECT 'Perfume para Mariana', 300000) x
WHERE u.nombre = 'Juan'
  AND NOT EXISTS (SELECT 1 FROM compras_planeadas c
                  WHERE c.usuario_id = u.id AND c.nombre = x.nombre);
