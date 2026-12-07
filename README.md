# PRMTE: Descarga de medidas del Coordinador Eléctrico Nacional

Script en Python que descarga las medidas de energía cada 15 minutos publicadas en
[medidas2.coordinador.cl](https://medidas2.coordinador.cl/) para una lista de medidores
y un rango de meses, y las guarda en un único archivo CSV por ejecución.

## Estructura

```
prmte/
├── prmte.py                # script principal
├── settings.example.json   # plantilla de configuración (versionada)
├── settings.json           # configuración local (no se sube a git)
├── README.md
├── .gitignore
└── output/         # archivos CSV generados (se crea solo)
```

## Requisitos

- Python 3.8 o superior.
- Conexión a internet.
- No hay que instalar dependencias: el script solo usa la biblioteca estándar.

## Configuración: `settings.json`

`settings.json` no se versiona, para no publicar la lista de medidores. La primera vez,
créalo a partir de la plantilla:

```powershell
Copy-Item settings.example.json settings.json
```

y edítalo con tus medidores y fechas:

```json
{
  "start_month": "2026-01",
  "end_month": "2026-10",
  "meters": [
    "CHIMBOZO_220_J1_ESC",
    "COLOSO_220_J1_ESC"
  ]
}
```

| Campo           | Descripción                                                                             |
| --------------- | ---------------------------------------------------------------------------------------- |
| `start_month` | Primer mes a descargar, formato `YYYY-MM`.                                             |
| `end_month`   | Último mes a descargar, formato `YYYY-MM` (se incluye).                               |
| `meters`      | Lista de identificadores de "Punto de Medida", escritos tal como aparecen en la página. |

- El rango puede ser de un solo mes (`start_month` igual a `end_month`) o de varios años.
- Los medidores repetidos se descargan una sola vez.
- JSON no admite comentarios: para desactivar un medidor hay que quitarlo de la lista.

## Uso

Desde una terminal en la carpeta del proyecto:

```powershell
python prmte.py                          # usa settings.json
python prmte.py otro_settings.json       # usa otro archivo de configuración
python prmte.py --output datos --workers 5
```

| Opción          | Por defecto                       | Descripción                     |
| ---------------- | --------------------------------- | -------------------------------- |
| `settings`     | `settings.json` junto al script | Archivo de configuración.       |
| `--output DIR` | `output`                        | Carpeta donde se guarda el CSV.  |
| `--workers N`  | `3`                             | Consultas simultáneas a la API. |

Al terminar, el script espera a que se presione Enter, para que la ventana no se cierre
si se ejecuta con doble clic.

## Cómo funciona

1. **Lee y valida `settings.json`**: formato de los meses, que el rango no esté invertido
   y que haya al menos un medidor.
2. **Descarga el catálogo de puntos de medida** (`/measurement-point/all`). Con él comprueba
   que cada medidor exista y obtiene su tensión y subestación, que la API exige en cada consulta.
   Los medidores que no aparecen en el catálogo se informan y se omiten.
3. **Hace una consulta por medidor y por mes** (`/measurement`), en paralelo según `--workers`.
   Ante errores del servidor (5xx), límite de solicitudes (429) o timeouts, reintenta hasta
   4 veces con espera creciente (2, 4, 8 s).
4. **Escribe un único CSV** con todos los resultados, ordenado por medidor (en el orden de
   `settings.json`) y luego por fecha y hora.

En consola se informa el estado de cada consulta:

| Estado      | Significado                               |
| ----------- | ----------------------------------------- |
| `OK`      | Mes descargado e incluido en el CSV.      |
| `NO DATA` | La API no devolvió medidas para ese mes. |
| `ERROR`   | La consulta falló; se muestra el motivo. |

El código de salida es `1` si alguna consulta terminó en `ERROR` y `0` en caso contrario.

## Archivo de salida

`output/PRMTE_YYYY_MM_DD_HH_MM_SS.csv` (fecha y hora de inicio de la ejecución).

- Separador `;`, codificación UTF-8 con BOM (se abre directamente en Excel).
- Una fila por intervalo de 15 minutos.
- Los encabezados están en español, igual que la exportación de la página web:

| Columna                                 | Contenido                                                        |
| --------------------------------------- | ---------------------------------------------------------------- |
| `Año`, `Mes`, `Día`             | Fecha local del intervalo.                                       |
| `Hora UTC`, `Hora Local`            | Hora del intervalo en UTC y en hora local.                       |
| `Inicio Intervalo`, `Fin Intervalo` | Minuto de inicio y de fin (0, 15, 30, 45).                       |
| `Punto de Medida`                     | Identificador del medidor.                                       |
| `Coordinado`                          | Empresa coordinada.                                              |
| `Serie Medidor`                       | Número de serie del medidor.                                    |
| `Subestacion`                         | Subestación.                                                    |
| `Fecha Ultima Lectura`                | Hasta cuándo hay datos del medidor.                             |
| `Principal`                           | `Sí` / `No`, si es el medidor principal.                    |
| 4 canales                               | Retiro e inyección de energía activa (kWh) y reactiva (kVArh). |

Si ninguna consulta devuelve datos, no se crea archivo.

## Notas de uso

- Cada ejecución descarga de nuevo todo el rango y crea un archivo nuevo; no sobrescribe los anteriores.
- Si un mes falla, el CSV se genera igual pero sin ese mes. Para completar, vuelve a ejecutar
  acotando `start_month` y `end_month` al mes que falta.
- El mes en curso queda incompleto hasta que el Coordinador publique el resto de las lecturas.
- La API usada es la que emplea la propia página web: no está documentada oficialmente y puede
  cambiar sin aviso.
- No subas mucho `--workers` para no saturar el servicio, y revisa los términos de uso de los
  datos del Coordinador Eléctrico Nacional.

## Licencia

[MIT](LICENSE)
