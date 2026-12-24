# Changelog

All notable changes to Transducin are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

---

## [1.2.0] — 2026-12-24

**Antes de actualizar desde 1.0.0:** cambian los códigos de medición del SR y varios valores del Revo (nasal y temporal, mRNFL, mGCIPL y copa óptica). Los SR ya guardados no se modifican y no son comparables en esos campos. El detalle está más abajo.

### Added (uso fuera de RetinaOS)
- Comando `transducin convert`: convierte `.opt`, `.e2e`, `.fda` y `.fds` en el propio equipo. No mueve ni cambia los originales, no usa la red y no pide NOEL ID. `--patient-id` escribe otro identificador. `transducin watch` abre el watcher de siempre
- La versión se publica como paquete instalable (wheel y sdist) en GitHub Releases
- `NOTICE`, y el aviso MIT de OCT-Converter en `THIRD_PARTY_LICENSES.txt` por el código incluido en `transducin/readers/`

### Fixed (publicación)
- SR: sin fecha en el nombre del archivo, el SR llevaba como fecha de estudio la del día de la conversión, distinta de la de su imagen. Ahora usa la de la imagen
- `pydicom` queda limitado a la serie 3: la 4 retira una opción que Transducin todavía usa
- El paquete instalado no incluía la página del dashboard
- `docker-compose.yml`: el servicio de la API arrancaba el watcher y fallaba, su healthcheck usaba `curl` (ausente en la imagen) y la carpeta de entrada era de solo lectura, así que los archivos no pasaban a `processed/`. La API, que no tiene autenticación, ahora solo escucha en el propio equipo (`TRANSDUCIN_API_BIND` lo cambia)
- README y página del proyecto: Topcon es experimental, sin imágenes y con mediciones solo en algunos archivos; la página anunciaba equipos Optovue que no se leen y omitía el Revo
- `pip install -e ".[dev]"`, citado en `CONTRIBUTING.md`, no existía

### Added (biometría y topografía del Revo, dic-2026)
- Biometría Revo: la topografía para la K se busca primero en la base del Revo (`SOCT.db`, sólo lectura; `REVO_SOCT_DB` cambia la ruta) y en la carpeta nativa del examen (`analysis.dat`, `params.dat`, `remarks.dat`), así no hace falta exportar su `.opt`. La K va en su propio grupo `Transducin-biometry-K-…`, con 111069 si el TopoTQF no es 1 o falta; con cilindro > 8 D no se manda. De 101 biometrías con topografía del mismo día, las 101 se leen así
- Biometría Revo: K de la topografía del mismo ojo y día (misma carpeta o `processed/`, la de hora más cercana), porque el MYOPI trae las K vacías. Km (`TOPOKM`), eje plano (`KFLATAXIS`, TABO) y días (`KTOPODAYS`); el grupo lleva la adquisición de la topografía en su identificador. Kf/Ks como `699664006`/`699662005` sólo con `TRANSDUCIN_BIO_TOPO_KFKS=1`. Queratometría con corrección de la escala lateral por profundidad (x · (1 + (z − 0.47) / 28.9 mm), escala axial / 1.351, círculo en 3.8 mm, 2.º armónico): contra la SimK de 10 ojos, Km ±0.56 D, eje ±9°, Kf/Ks rms 0.47 D (máx. 1.04 D); sin la corrección el error crecía con la profundidad de la córnea en la imagen hasta 4.9 D
- Topografía Revo: Km y K posterior con todos los meridianos (16 o 26); antes sólo los 16 primeros
- Biometría Revo: de las 10 tomas (`S0`…`S9`) y la profundidad de ventana de cada imagen (`CEP`) salen por toma AL, ACD, LT y CCT; se guardan ACD y LT (promedio de tomas válidas), las SD de AL/ACD/LT/CCT y el número de tomas válidas. AL y CCT siguen saliendo de MYOPI cuando los trae. AL, ACD, LT y CCT por toma con una recta sobre el camino óptico (no un índice fijo), calibrada con 8 ojos fáquicos de 6 pacientes (AL 21.4–29.2 mm): AL ≤ 14 µm, ACD ≤ 11 µm, LT ≤ 5 µm, CCT ≤ 1 µm por toma frente al equipo; con índices fijos la AL se desviaba hasta 0.23 mm. Las tomas desmarcadas en el equipo vienen con el byte de válida en 0 y no entran al promedio
- Biometría Revo: pupila del chunk `WTW` (escala de cámara deducida, 0.0986 mm/px). El WTW no se manda: el chunk trae siempre el valor por defecto del equipo (13.6 mm), y los valores editados por el operador no quedan en el `.opt`
- Biometría Revo: QI estimado (17.782 × media de TOMOSQIR y TOMOSQIC − 5.299; 12 ojos, QI 2 a 10) en la nota; con QI < 4 o sin tomas válidas el grupo lleva 111069
- Biometría Revo, ojos sin cristalino detectado en la mitad de las tomas válidas (LIO o afaquia): no se mandan ACD, LT ni la AL de las tomas. El tipo de ojo (fáquico / LIO) no está en el `.opt` y el equipo corrige la AL de un pseudofáquico (+0.094 mm en un ojo con LIO acrílica)
- Topografía Revo (anterior con `TOPOCOREL`): Km anterior (círculo de 3 mm, escala axial / 1.369), K posterior media y paquimetría central, en un grupo `Transducin-topography-`. `TopoTQF` ≠ 1 marca la calidad como subóptima. Contra el equipo (26-feb-2026): Km OD 43.08 / OS 42.87 (equipo 42.7 / 42.9), K posterior −6.09 / −6.01 (−6.1), CCT 545 / 559 (546 / 559). Kf/Ks/eje/excentricidad no se mandan
- SR: códigos SNOMED-CT `363948008` (ACD), `370959001` (LT) y privados `PUPILD`, `ALSD`, `ACDSD`, `LTSD`, `CCTSD`, `BIONSCANS`, `TOPOKM`, `TOPOKPOST`

### Fixed (biometría)
- K1/K2 (`699664006` / `699662005`, conceptos de **potencia**) se mandaban en mm; ahora van en dioptrías (`[diop]`, 337.5 / radio). Desde MYOPI se acepta radio o potencia; vacías no se mandan

### Added (capas de la mácula del Revo, dic-2026)
- Mácula Revo: retina interna (`IRET*`), externa (`ORET*`) y MZ/EZ-EPR (`EZRPE*`) en la rejilla ETDRS, y mínimo y máximo por subcampo (`…MIN…`/`…MAX…`, también `RET…` para la retina completa). Comparado con el Revo del titular (26-feb-2026): casi todos los subcampos a ≤ 3 µm

### Fixed (análisis ganglionar del Revo, dic-2026)
- El «mRNFL» macular del Revo medía GCL − NFL (la capa de células ganglionares) y el «mGCIPL» INL − GCL (IPL + INL), en un círculo de 1–6 mm. Ahora se calculan como la vista «Ganglionar» del equipo: mRNFL = NFL − TOP, GCL+IPL = IPL − NFL y GCC = IPL − TOP, en el anillo elíptico 0.5 × 0.6 – 2.0 × 2.4 mm con promedio, mínimo y 6 sectores (`MRNFL*`, `MGCIPL*`, `MGCC*`). También en Widefield 3D, que ahora trae la rejilla ETDRS completa y el GCC. Comparado con el Revo del titular: NFL de 2 máculas y GCC de 1 Widefield a ≤ 3 µm por sector; ETDRS del Widefield a ≤ 2 µm. **Los SR de Revo ya guardados traen mRNFL y mGCIPL de otras capas**

### Added (nervio óptico, dic-2026)
- Revo: el SR de disco trae la RNFL peripapilar por las 12 horas de reloj (`RNFLCLK01`–`RNFLCLK12`, vistas como en la foto de fondo), los hemisferios superior e inferior (`RNFLHEMSUP`/`RNFLHEMINF`), el perfil TSNIT cada 5° (`RNFLTSNIT000`–`RNFLTSNIT355`) y su desviación estándar (`RNFLSD`). Se calculan sobre el mismo anillo de 3.4 mm. Comparado con el reporte del Revo de 2 ojos (26-feb-2026): reloj ±3 µm, hemisferios y desviación iguales
- El grupo de disco también lleva el SQI medio (DCM `111029`); antes solo iba en el de mácula

### Fixed (rótulos para Gass, dic-2026)
- Revo: los volúmenes de pocas posiciones (< 100 cortes) con resolución axial de segmento anterior (≥ 3.3 µm/px) se clasifican como `anterior`. Antes la topografía de 28 cortes quedaba como `macular` por el «OCT» del nombre del archivo y el SR medía «grosor foveal» sobre la córnea. Confirmado en la PC del Revo (2026-12-13): las 3 topografías del 10-dic son 28×1024 a 3.724 µm/px; los cubos de retina, 2.444 o 2.8 µm/px; ~60 volúmenes 18×1024 a 3.724 µm/px (tokens OCT/HD_LINE) que salían «hd_line» pasan a «anterior», y el titular confirmó viendo 3 de ellos que son córnea. Además, se leen los nombres con sello de hora de copia al final
- `ProtocolName` nunca queda vacío (`unknown` si no hay tipo) y `TOPO`/`ANTERIOR` se escriben como `anterior` (antes `anterior_segment`, que Gass no reconocía)
- No se genera ni se sube un SR sin ningún número (antes solo se omitía si el tipo era `unknown`; con tipo vacío salían SR vacíos)
- La capa de fibras de un cubo macular usa códigos privados `MRNFLAVG`/`MRNFLSUP`/`MRNFLINF`/`MRNFLNAS`/`MRNFLTEMP`; `131264`–`131268` quedan solo para la RNFL peripapilar. **Un lector que tomaba la mRNFL por `131264` debe cambiar**
- Revo: nuevo tipo `wide_3d` para el «Widefield 3D / Photo» (256×768, 12 mm), que antes salía `macular` (o `optic_nerve` por el nombre de archivo, que es el que puso Transducin al moverlo a processed). Como en el reporte del equipo, el SR lleva ETDRS/GCIPL de mácula y RNFL peripapilar + disco
- Revo: con señal mala (SQI media < 0.5 o más de la mitad de los cortes < 0.5; equivale al «QI: NG» del equipo) las medidas de disco se mandan igual pero marcadas con DCM `111069` (calidad subóptima). Comprobado con un caso real: Revo NFL 45 / C/D 0.05 / C/D V 0.10, Transducin 46 / 0.05 / 0.10. Sin disco marcado en `DMARKERS` (≥ 10 cortes) no se mide disco
- Revo: si el anillo de RNFL de 3.4 mm sale del volumen (disco cerca del borde), no se da RNFL pero sí el C/D (antes un sector vacío hacía fallar todo el bloque)
- `docs/contrato-sr-y-protocolos.md`: tipos de estudio, códigos del SR por grupo, códigos viejos y por qué el Spectralis no trae C/D

### Changed (terminología del SR)
- Los códigos de medición del SR se corrigen tras auditarlos: los SNOMED-CT que se emitían no existen (y `252416005`, usado como procedimiento, es «Histopathology test»). La rejilla ETDRS pasa a LOINC (`57109-1` a `57117-4`, uno por subcampo), el RNFL a DCM (`131264` a `131268`, uno por sector), C/D, C/D vertical, longitud axial, CCT, K1, K2 y el procedimiento a conceptos SNOMED-CT reales, y la calidad de imagen a DCM `111029`. El mGCIPL, sin código estándar, usa códigos privados `99OFTALMOS`; el mínimo foveal de Cirrus sale como `MGCIPLMIN` y ya no se confunde con un promedio. Nasal y temporal dejan de llevar modificador topográfico. **Los SR nuevos no son legibles por lectores que solo conozcan los códigos anteriores**; `api.py` y `verify_sr.py` leen ambos, y los SR ya guardados no se modifican
- Pendiente: DCM `111029` pide rango 0-100 y unidad `%`; el SQI sigue en su escala 0-1

### Added
- Revo (ADR-034): la copa óptica se calcula con el plano que une las dos puntas del borde del disco de `DMARKERS` (columna y fila axial), desplazado 150 µm hacia el vítreo; reproduce el reporte del equipo (n = 2 ojos, SOCT 21.5.x; diferencias ≤ 0.01 en C/D y ≤ 0.014 mm² en áreas). El SR emite con nombre propio C/D horizontal, área de copa, profundidades media y máxima y diámetros del disco y de la copa. Si faltan las filas axiales de los marcadores se usa en todo el volumen el método anterior y se marca `ASSUMED`
- Revo: el SLO integrado `FNDSIR` lleva un `PixelSpacing` aproximado (ancho del escaneo / 632 px) y su descripción dice «escala aprox.»; supuesto sin validar contra el equipo
- Revo: el SLO integrado `FNDSIR` (632×632) se exporta como imagen DICOM cuando trae contenido real (no ceros ni plano). Aún no se sabe si es una imagen retiniana; el titular debe confirmarlo viéndola
- Scripts `orthanc_pull_own.py` (descarga de los estudios de un PatientID, solo lectura, con MANIFEST.json) y `orthanc_push_derived.py` (convierte y sube derivados; simulación por defecto, `--yes` para subir)
- Revo: todos los DICOM de un mismo `.opt` (OCT, SLO, en-face, etc.) llevan un identificador de adquisición común (`(0009,1030)`) para que el visor asocie cada volumen con sus propias imágenes de referencia
- Revo: los «Wide Field» de 8 posiciones, ≥ 1024 A-scans, ≥ 3.3 µm/px y ≤ 10 mm (córnea) se clasifican como segmento anterior, no como Wide Field retiniano. Regla inferida de 2 volúmenes propios; falta confirmarla con más ejemplos
- Revo: el DICOM OCT lleva la posición de la fóvea usada para medir (etiqueta privada `(0009,1023)`, fracciones del en-face, método `geometric_estimate`) para que el visor centre la rejilla ETDRS en ese punto

### Added (documentación)
- `docs/revo-orientacion-y-geometria.md`: resumen de ADR-033 y ADR-023 para Revo (orientación validada, geometría que reproduce el reporte, lo que sigue sin validar en otros equipos y cómo repetir la validación). `docs/validacion-en-equipo.md` marca como resueltos los puntos de orientación de Revo.

### Changed (ADR-033 — los valores de Revo guardados antes de este cambio tienen nasal/temporal invertidos)
- Revo: la orientación del A-scan se corrigió con datos (disco óptico en volúmenes widefield y 11 reportes del fabricante): el índice crece hacia nasal en OD y hacia temporal en OS, es decir, el marco crudo es el del visor. El código suponía lo contrario, por lo que ETDRS, mRNFL, mGCIPL y pRNFL de Revo tenían nasal y temporal intercambiados. Nueva constante `etdrs.REVO_VALIDATED`; `LEGACY_ASSUMED` queda solo para comparaciones. Spectralis, Topcon y Cirrus no cambian (el parámetro `orientation` es opcional en `compute_etdrs`, `compute_rnfl_sectors`, `compute_gcl_ipl`).
- Revo: el ETDRS usa nueve regiones disjuntas (cuadrantes de 90°) en lugar de medios anillos que se solapaban, y el círculo central (CMT y ETDRS-C) tiene radio de 525 µm (antes 500 µm; empírico, reproduce el reporte del fabricante).
- Revo: el RNFL peripapilar usa el anillo de radio central 1750 µm y 0.10 mm de grosor (antes 1700 ± 100 µm, con sesgo de +4 µm frente al reporte).
- Revo: en volúmenes 3D maculares sin disco (≥ 6 mm) la medición se centra en la foseta estimada (`find_foveal_pit`, mínimo de espesor suavizado) y no en el centro del volumen; sin depresión creíble se mantiene el centro del volumen. El método queda en el DICOM (`(0009,1023)`, `method`).
- Con los `.opt` de validación (derecho e izquierdo, 26/02/2026 y 21/04/2026): ETDRS widefield RMS 0.9 µm frente al reporte, CMT 3D 289.3 y 286.9 µm (reporte: 289 y 287), pRNFL a ≤ 1.5 µm. Los SR de Revo ya guardados en Orthanc deben regenerarse bajo decisión del titular.

### Fixed
- Spectralis: en un volumen de nervio óptico los B-scans circulares (los únicos que traen la frontera RNFL/GCL) se detectan y el pRNFL sale del círculo interno, con cuadrantes TSNIT; antes se aplicaba el cálculo macular al volumen y salían 98.8 µm sin inferior. Verificado con un examen propio contra su reporte (ojo derecho: promedio 113.6 vs 113; superior 129.7 vs 130; inferior 153.6 vs 151; nasal 87.5 vs 90; temporal 82.9 vs 83 µm). El ojo izquierdo (promedio 115.2, superior 143.7, inferior 154.3, nasal 80.7, temporal 81.3 vs reporte 115, 143, 151, 83, 82 µm) también se emite: `extract_all` guarda un conjunto por ojo y tipo (macular y disco), antes el de disco se pisaba cuando compartían archivo
- Spectralis: el pRNFL de un *circle scan* se repartía en cuadrantes que se solapaban (el inferior duplicaba parte del temporal) y se intercambiaban nasal y temporal en el ojo izquierdo; ahora son cuatro cuadrantes TSNIT de 90° que no se solapan, iguales en ambos ojos. Falta validar contra el reporte con un circle scan real: el SR de disco de los archivos propios no sale de esta ruta
- SR: el «Signal to Noise Ratio» con valor 0.0 (sin dato) ya no se escribe
- Revo: en escaneos anchos (≥ 9 mm) que incluyen el disco (DMARKERS) el CMT, el ETDRS y los sectores maculares se medían en el centro del volumen, que queda cerca del disco y no en la fóvea (≈ +50 µm). Ahora se localiza la foseta (mayor depresión local del grosor ILM→ISOS, ≥ 60 µm, a 3–6 mm del disco) y se mide ahí; sin evidencia de foseta no se calcula nada (`fovea_not_centered`). Con archivos propios el CMT pasó de 338/344 a 287–290 µm, en línea con Spectralis (283/288 µm). Es una estimación geométrica, no un marcador del equipo; sigue sin reporte de Revo para confirmarla
- Spectralis: el centinela `0xFFFF` (sin dato) de los B-scan se muestra en negro, no como franja blanca en volúmenes inclinados

### Added
- Revo: el DICOM OCT incluye el bloque de capas (ADR-028) con los contornos de segmentación del equipo (ILM, NFL, GCL, IPL, INL, OPL, ELM, ONL, EZOS, ISOS, BM; ELM y ONL marcados como inferidos: en archivos propios el ELM queda por encima del ONL); solo si los cortes coinciden con los B-scan y las filas caben en la imagen. Buscador de SLO y mapa de grosor de Revo siguen pendientes de validar la geometría
- Buscador de SLO: `thickness_gray_png_b64` (grosor en grises, LA) para que el visor aplique escalas de color y calcule mapas de cambio; se conserva el PNG coloreado por compatibilidad
- Spectralis: contornos de capa (`transducin/layer_contours.py`) y buscador de SLO con mapa de grosor en color (`transducin/slo_finder.py`) dentro del DICOM de imagen (bloque privado, ADR-028 propuesto); un SR por ojo (`extract_all`); tipo de estudio por volumen (nervio óptico / macular) por extensión angular
- `SpectralisE2EAdapter.to_dicom`: un DICOM OphthalmicTomographyImage por volumen B-scan del `.e2e` (mismo StudyInstanceUID; el primero coincide con la lateralidad del SR). No escribe PixelSpacing/SliceThickness (posX/posY vienen en grados, no en mm) ni el nombre del archivo; la extensión angular queda en ImageComments. Tests: `tests/test_spectralis_to_dicom.py`
- ADR-027 (propuesto): lectura de píxeles de Spectralis `.e2e` solo en local. `E2EReader.read_bscans()` decodifica los cortes B-scan (flotante propio de 16 bits + transformada logarítmica, verificado valor por valor contra una referencia) y el fondo de ojo; `BScanVolume` en `readers/_layers.py`. `scripts/e2e_contour_viewer.py`: HTML local con cortes y contornos de capa para comprobar a simple vista el mapeo de IDs; se niega a escribir dentro del repo. Tests sintéticos: `tests/test_e2e_pixels.py`, `tests/test_e2e_contour_viewer.py`
- Identidad por alias (ADR-026, fase 1): `OCTClinicalData.device_patient_id` y propiedades `patient_id` / `patient_id_source` (`noel` | `device` | `filename` | `none`); `noel_id` queda como alias opcional
- `E2EReader.read_patient_id()` y `FDAReader.read_patient_id()`: leen solo el campo del identificador interno del archivo (sin nombre ni fecha de nacimiento)
- `opt_to_dicom()`, `build_dicom_oct()` y `build_dicom_enface()` aceptan `patient_id` opcional
- Tests: `tests/test_patient_identity.py`
- `E2EReader.read_thickness_map()` y `FDAReader.read_thickness_map()` ya calculan CMT, ETDRS, mRNFL y mGCIPL (y pRNFL en circle scans) desde la segmentación embebida; los adapters Spectralis (D1) y Topcon (D2) dejan de devolver `None` (ADR-022, enmienda)
- `read_layer_volumes()` en ambos readers; `transducin/readers/_layers.py` (`LayerVolume`, `ThicknessMapData`)
- `measure_e2e_volume()` / `measure_fda_volume()`: lógica de medición compartida entre extractores y readers
- Tests con archivos sintéticos: `tests/test_readers_layers.py`, `tests/_synthetic.py`

### Changed
- `build_sr()` ya no exige `noel_id`: `PatientID = patient_id` (puede ir vacío); fecha de nacimiento y respaldo de `PatientName` solo desde datos de origen o un NOEL válido
- Adapters Spectralis/Topcon y sus extractores conservan el identificador interno del equipo aunque no sea NOEL
- Sin cambios en los watchers de producción

### Fixes
- Spectralis `.e2e`: `posX/posY` están en grados (0.3 mm/°, según el reporte de Heidelberg), no en mm; los sectores ETDRS se orientan por la posición de cada corte en el SLO (superior = y menor) en vez de suponer corte 0 = superior y la convención de Revo. Con el ojo derecho de 25 cortes los 8 sectores coinciden con el reporte de Spectralis a ~4 µm de promedio; el centro queda a 9 µm (el técnico centra la rejilla a mano). Los metadatos de corte se ordenan por índice real
- SR: fabricante y modelo según el equipo (Spectralis/Topcon ya no salen como Revo FC130)
- Se elimina la dependencia de `oct_converter` en Spectralis y Topcon: se retiran los extractores antiguos `extract_from_e2e` / `extract_from_fda` (no los usaba ningún adaptador y leían nombre y fecha de nacimiento del paciente) y su prueba de paridad. `boct_converter` (Bioptigen) conserva `oct_converter` como dependencia opcional con import diferido
- Hot folder genérico (Spectralis/Topcon): el SR y el nombre estandarizado usan el PatientID efectivo (alias NOEL o identificador del equipo, ADR-026) en vez de exigir NOEL ID; `.e2e` produce DICOM de imagen + SR en el mismo estudio
- Spectralis `.e2e`: el mapeo de IDs de contorno (BM = contorno 9) no coincidía con archivos reales de un Spectralis, que traen los contornos 0–6, 8, 14–16 y el más profundo es el 1; con ese mapa `read_thickness_map()` devolvía 0 mapas. `measure_e2e_volume` ahora elige entre dos mapas (`oct_converter_contiguous`, histórico, y `heyex_ids`: ILM=0, BM=1, RNFL/GCL=2, IPL/INL=4) validando el orden geométrico de las capas, y no mide si ninguno es consistente. Las mediciones con `heyex_ids` quedan como `extraction_confidence="assumed"` y con nota: es una hipótesis respaldada por geometría y por coincidencia entre archivo individual y consolidado, no por documentación de Heidelberg; falta compararla con el valor del reporte del equipo
- `FDAReader` fallaba con numpy ≥ 2.3 (`np.fromstring` binario eliminado)
- Capas FDA ausentes (valor crudo 0) ahora son NaN y no "altura de imagen"
- Adapters D1/D2: sin lateralidad conocida no se miden sectores (antes el extractor asumía ojo derecho)
- Watcher `.opt`: sin NOEL ID el DICOM ya no lleva `PatientID="UNKNOWN"` sino `""`
- Watcher `.opt`: ahora pasa `study_type`/`study_time` a `opt_to_dicom()`; antes `ProtocolName (0018,1030)` salía vacío y Gass no podía clasificar el scan
- Tests de regresión en `tests/test_watcher_dicom.py`
- `docker-compose.yml`: la imagen `orthancteam/orthanc:24.6.0` no existe (ahora `24.6.3`) y el healthcheck usaba `curl`, ausente en la imagen (ahora bash + `/dev/tcp`)
- CI: `ci.yml` instala `construct`; `ruff check` y `ruff format --check` pasan (se ignoran `BLE001`/`S110`/`S112` por degradación elegante deliberada)

### Added (modelo de evidencia de lateralidad, solo observación)
- `transducin/laterality_evidence.py`: fuentes agrupadas por **origen del dato** (DICOM 0020,0060/0062/9072 y privados de Cirrus = un solo origen; metadato nativo; geometría de adquisición, p. ej. signo de OCTPARAMS tag 23 en Revo; nombre de archivo = fuente débil; confirmación médica y localizador sin productor aún). Estados: declarada / inferida / confirmada / conflicto / desconocida. Un conflicto no se rotula como ojo equivocado. No cambia lateralidad ni emisiones
- Log sombra v2: evidencia por emisión, categorías de R1 (`defaulted`, `conflict`, `concordant_multi_source`, `unverified_single_source`, `inferred_only`, `no_evidence_available`, `confirmed`), interruptor inmediato (`TRANSDUCIN_SHADOW_DISABLE` o archivo `DISABLE` en el directorio del log), informe Markdown (`scripts/shadow_report.py --md`)

### Added (registro en modo sombra R1–R6, desactivado por defecto)
- `transducin/shadow_log.py`: registra por emisión (SR y webhook a Graefe) banderas de riesgo R1–R6, ruta, fuente de lateralidad, origen del centro y procedencia, **sin cambiar ninguna medición ni emisión**. Local, fuera de Git, sin PHI (HMAC-SHA256 con clave 0600), retención 30 días configurable, nunca lanza. Se activa con `TRANSDUCIN_SHADOW_LOG_DIR` y una clave HMAC
- `scripts/shadow_report.py` (`structural` / `corpus` / `log`): frecuencias agregadas sin identificadores; `validation/informe_modo_sombra_2026-11-04.md`
- Enganches de solo lectura en `build_sr` y `_notify_graefe`; 21 pruebas (SR y payload idénticos con el log activado y desactivado)

### Added (ETDRS v2 y segundo cálculo experimental, sin conectar a salidas clínicas)
- `transducin/etdrs.py`: ETDRS v2 con 9 regiones disjuntas (cuadrantes de 90°), µm reales por eje, orientación explícita (`Orientation`, con estado `validated`), centro con origen (`geometric` / `foveal_candidate_min_thickness` / `foveal_registered`) y cobertura por región; no se llama CMT sin centro foveal registrado y validado. La ruta legacy (`compute_etdrs`) y Revo/Cirrus no cambian
- Topcon experimental: segundo mapa ILM→RPE candidato (`RETINA_1→RETINA_3`) y comparación con ILM→BM; mapeo versionado v0.2.0 con la evidencia de TrueMap 2.12 / 2009 y Chen 2019; `RETINA_3` = posible límite RPE / OS-RPE
- `scripts/compare_etdrs_legacy_v2.py` y `validation/informe_comparativo_2026-11-04.md`
- Hallazgos sin corregir (solo documentados): sectores solapados en `compute_etdrs` (Revo); semi-cuña nasal (51 %) en `cirrus_extractor._etdrs_from_map`

### Added (Topcon 3D OCT-1000 Mark II, experimental)
- Espesor ILM→BM **experimental** (`transducin/topcon_experimental.py`, `scripts/topcon_experimental_thickness.py --experimental`, `TopconFdaAdapter(experimental=True).experimental_thickness()`): solo 3DOCT-1000MK2, usa `RETINA_1`/`RETINA_4` sin modificarlos, verifica la escala axial (3,5 µm/px), marca contornos ausentes y geometría inválida, `measurement_provenance = vendor_contour_derived`; **no** alimenta `cmt_um`, SR, DICOM cuantitativo ni Graefe
- Mapeo `RETINA_1..4 → ILM / IS/OS / OS/RPE / BM` como **hipótesis versionada e inmutable** (`transducin/topcon_retina_map.py`), no usada por el lector ni el adapter de producción
- Visor interactivo de contornos (`scripts/topcon_contour_viewer.py`): HTML autocontenido; etiquetas nativas y anotaciones manuales separadas; exportación JSON
- Política de cobertura ETDRS por adaptador (`transducin/etdrs_policy.py`): Revo/Cirrus sin cambios; Spectralis y Topcon con `STRICT`
- `boct_converter`: lateralidad solo con token OD/OS aislado o explícita (`--laterality`), calibración explícita (`--pixel-spacing-mm`, `--slice-thickness-mm`) y aviso en `ImageComments` si no hay calibración
- `FDAReader.read_device_info()`; `ThicknessMapData.notes` (avisos de cálculo)
- Documentación en `validation/`: contornos Topcon, contraste con Heidelberg (eyepydata), problemas de OCT-Converter, política ETDRS

### Added (deploy)
- `deploy/start_transducin.sh` y `deploy/org.oftalmos.transducin.plist`: LaunchAgent de la API (puerto 8004) en lumen

### Changed
- Revo (ADR-034): el código SNOMED 363932005 «Cup to disc ratio» pasa a ser la razón de áreas copa/disco (antes, el promedio de C/D vertical y horizontal); los SR anteriores no son comparables en ese valor. Se quita el filtro de cortes de menos de 30 px: el diámetro vertical del disco cuenta todos los cortes con marcadores, como el reporte

---

## [1.1.0] — 2026-11-02

### Fixes
- **Versión sincronizada**: `pyproject.toml`, `transducin/__init__.py` y `transducin/api.py` ahora reflejan el mismo número de versión; `[tool.bumpver.file_patterns]` actualizado para rastrear los tres archivos

### Validation corpus
- Añadidos resultados de corpus completo: `validation/full_corpus_results.csv` (351 archivos, 5 grupos dispositivo/site), `validation/full_corpus_stats.txt`, `validation/pipeline_stats.txt`
- Script de validación: `validation/run_full_batch.py`

### Diagnóstico CMT gap
- Investigación del 25% de maculares sin CMT: todos corresponden a FC130 SOCT 21.1.2 con BOTTOM layer en ceros; no es un error del pipeline sino una limitación del segmentador open-source en patología estructural avanzada (drusen, fibrosis sub-RPE)

---

## [1.0.0] — 2026-04-27

Primera versión pública. Pipeline completo para:

- **Optopol Revo FC130**: parser `.OPT` con especificación del formato chunk-container documentada por primera vez; B-scans → `OphthalmicTomographyImageStorage`; imágenes SLO/ENFACE/ANGPRV/OCTA_MIP → `OphthalmicPhotography8Bit`; extracción clínica CMT, ETDRS 9 sectores, pRNFL (anillo peripapillar), mRNFL, mGCIPL, biometría (AL, CCT, K1/K2), C/D ratio; SR TID 1500/1501 con SNOMED-CT y UCUM
- **Zeiss Cirrus HD-OCT**: extracción de CMT, ETDRS, RNFL, GCL/IPL desde tags privados coding scheme `99CZM` en `.EX.DCM`; SR TID 1500 vendor-aware; pipeline OCR para PDFs Cirrus (pdfplumber + pdf2image, MIT)
- **PTS 925Wi Optopol**: DICOM Secondary Capture (SOP OPV `1.2.840.10008.5.1.4.1.1.80`) con PDF embebido; `pts925_watcher` como servicio Orthanc-polling
- **Lateralidad**: inferida del signo aritmético de OCTPARAMS tag 23 (posición foveal horizontal en mm); validado al 100% en 18 archivos de dos modelos y tres versiones de software (11.5.0–21.1.2)
- **DMARKERS**: discriminador determinístico optic_nerve vs macular; override sobre inferencia por dimensiones
- **AnatomicRegionSequence**: T-AA700 (segmento anterior), T-AA610 (segmento posterior), T-AA630 (nervio óptico) en todas las instancias de imagen y SR per DICOM CP-1676
- **PixelSpacing calibrado**: derivado de PARAMS.DAT (µm/px real por scan)
- **Fechas de adquisición**: 8 tags DICOM (`AcquisitionDate/Time`, `ContentDate/Time`, `StudyDate/Time`, `SeriesDate/Time`) poblados desde UID del scan en PARAMS.DAT
- **PatientID**: vacío (`""`) cuando no hay NOEL ID — nunca `"UNKNOWN"` en producción
- **Protocolo NOEL**: `apellido_paterno[:2] + apellido_materno[0] + nombre[0] + YYYYMMDD` como PatientID universal
- **C-STORE → Orthanc PACS** vía pynetdicom; hot-folder watcher multivendor con `watchdog`
- **Licencia Apache 2.0**: PyMuPDF (AGPL-3.0) reemplazado por pdfplumber + pdf2image (MIT)
- **JOSS**: `paper.md` + `paper.bib` en raíz del repo
- **Tests**: 22 pytest cubriendo magic bytes, CMT, ETDRS, BM/BOTTOM fallback, NOEL ID, OCTPARAMS tag 23, tipos de scan

[1.2.0]: https://github.com/oftalmos-org/transducin/releases/tag/v1.2.0
[1.0.0]: https://github.com/oftalmos-org/transducin/releases/tag/v1.0.0
