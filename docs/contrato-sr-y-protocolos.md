# Contrato de Transducin con los visores (Gass, OHIF)

Qué escribe Transducin para que un visor sepa **qué tipo de estudio es** y **qué mide cada número del SR**.
Los SR guardados antes de la auditoría de terminología (PR 10, dic-2026) usan códigos viejos; los lectores
deben seguir aceptándolos (ver «Códigos viejos» al final).

## Tipo de estudio: `ProtocolName (0018,1030)`

Toda imagen OPT y OP que crea Transducin lleva `ProtocolName`, **nunca vacío**:

| Valor | Qué es |
|---|---|
| `macular` | cubo macular |
| `optic_nerve` | cubo de disco óptico (ONH) |
| `rnfl_circle` | círculo peripapilar (Spectralis, Topcon) |
| `angio` | OCT-A |
| `wide_3d` | Revo «Widefield 3D / Photo» (12 mm, 768×256): mácula y disco en el mismo cubo; SR con grupo macular **y** de disco |
| `anterior` | segmento anterior / topografía corneal (antes `anterior_segment`; el visor debe aceptar ambos) |
| `wide_field`, `ultra_wide`, `hd_line` | escaneos de línea o campo amplio de retina |
| `fundus`, `widefield` | fotos |
| `unknown` | Transducin no pudo saber el tipo |

Revo: los volúmenes de menos de 100 cortes con resolución axial ≥ 3.3 µm/px (la del módulo anterior; la
retina del Revo usa 2.6–2.8 µm/px) son `anterior`, aunque el nombre del archivo diga `OCT`. Un estudio
`anterior` no lleva SR macular.

## SR (TID 1500)

Transducin **no sube un SR que no tenga ningún número**.

**Calidad.** Si la señal es mala (en Revo, lo que el equipo marca «QI: NG»), las medidas se mandan igual pero el
grupo lleva una evaluación cualitativa `SQIEVAL` (99OFTALMOS) = DCM `111069` «Image quality is suboptimal». El
visor debe mostrarlas con aviso y **no usarlas en la progresión**. El SQI medio va como DCM `111029` (escala 0–1).

Cada grupo de mediciones lleva un `TrackingIdentifier` que empieza por `Transducin-macular-`,
`Transducin-peripapillary-`, `Transducin-biometry-` o `Transducin-topography-`, y un sitio anatómico (`FindingSite`).

### Mácula (sitio: Retina / Fovea centralis)

| Código | Esquema | Qué es |
|---|---|---|
| `57109-1` | LN | grosor central (CMT, subcampo central ETDRS) |
| `57110-9` … `57117-4` | LN | subcampos ETDRS internos y externos |
| `MRNFLAVG`, `MRNFLMIN`, `MRNFLGS`, `MRNFLGSN`, `MRNFLGIN`, `MRNFLGI`, `MRNFLGIT`, `MRNFLGST` | 99OFTALMOS | Revo: capa de fibras **macular** (ILM a NFL/GCL) en la rejilla ganglionar: promedio, mínimo y 6 sectores |
| `MGCIPLAVG`, `MGCIPLMIN`, `MGCIPLGS` … `MGCIPLGST` | 99OFTALMOS | Revo: GCL+IPL (NFL/GCL a IPL/INL), misma rejilla |
| `MGCCAVG`, `MGCCMIN`, `MGCCGS` … `MGCCGST` | 99OFTALMOS | Revo: GCC = NFL+GCL+IPL («NFL+GCL+IPL» del Revo), misma rejilla |
| `MRNFLSUP`/`INF`/`NAS`/`TEMP`, `MGCIPLSUP`/`INF`/`NAS`/`TEMP` | 99OFTALMOS | Topcon: cuadrantes en un círculo de 1–6 mm (el Revo ya no los manda) |
| `MGCIPLMIN` | 99OFTALMOS | GCIPL mínimo (Cirrus: mínimo foveal del PDF; Revo: mínimo del anillo) |

**Otras capas del Revo en la rejilla ETDRS** (mapas «Espesor retinal interno», «externo» y «MZ/EZ-RPE»): código =
prefijo + subcampo (`C`, `S1`, `N1`, `I1`, `T1`, `S2`, `N2`, `I2`, `T2`), todos 99OFTALMOS:

| Prefijo | Capa | Contornos |
|---|---|---|
| `IRET` | retina interna | ILM a INL/OPL |
| `ORET` | retina externa | INL/OPL a Bruch |
| `EZRPE` | MZ/EZ-EPR | ONL/IS a Bruch |

Mínimo y máximo por subcampo (selector «Mínimo»/«Máximo» del Revo): prefijo + `MIN`/`MAX` + subcampo, también para la
retina completa con prefijo `RET` (por ejemplo `RETMINC`, `EZRPEMAXS1`); son el percentil 0.1 y el 99.9 del subcampo (casi exactos, sin depender de un solo píxel con ruido). Son dato de apoyo: el valor principal es el promedio. Comparado con el Revo (retina total, interna, externa y MZ/EZ): casi todos los sectores a ±5 µm, el peor a 11 µm; el mínimo del anillo
interno puede diferir hasta ~20 µm porque cae en la pendiente de la foseta y depende del centrado (el Revo usa el suyo). El
volumen no se manda: es promedio × área (centro 0.785, cada cuarto interno 1.571 y externo 5.301 mm²).

**Rejilla ganglionar del Revo** (vista «Ganglionar» y Widefield 3D): anillo elíptico centrado en la fóvea, radios
0.5 × 0.6 mm a 2.0 × 2.4 mm (vertical × horizontal), con 6 sectores de 60°: S (60–120°), SN (0–60°), IN (300–360°),
I (240–300°), IT (180–240°), ST (120–180°), donde 0° es nasal y 90° superior. Hemisferios `…HEMS` / `…HEMI`:
mitad superior e inferior del mismo anillo. El mínimo es el percentil 1 del
anillo. Validado con el Revo en 2 máculas y 1 Widefield (2026): sectores a ≤ 3 µm, promedio y mínimo a ≤ 1 µm.

**Los SR de Revo anteriores a dic-2026 traen mRNFL y mGCIPL de otras capas** (GCL sola e IPL+INL): no usarlos.

### Disco (sitio: Optic nerve head)

| Código | Esquema | Qué es |
|---|---|---|
| `131264` | DCM | RNFL peripapilar **promedio (global)** |
| `131266` / `131265` / `131268` / `131267` | DCM | RNFL peripapilar superior / inferior / nasal / temporal |
| `247225001` | SCT | C/D (en Revo, razón de áreas; ADR-034) |
| `370937003` | SCT | C/D vertical |
| `HCDR`, `DISCAREA`, `RIMAREA`, `CUPVOL`, `CUPAREA`, … | 99OFTALMOS | resto de medidas de disco (ADR-034) |
| `RIMVOL` | 99OFTALMOS | Revo: volumen del borde sobre el plano de la copa (mm³) |
| `RIMDISCMIN` | 99OFTALMOS | Revo: mínimo borde/disco (0–0.5) |
| `DDLS` | 99OFTALMOS | Revo: etapa DDLS 1–10, con corrección por diámetro vertical del disco |
| `CUPVHRATIO` | 99OFTALMOS | Revo: copa, diámetro vertical / horizontal |
| `QI` | 99OFTALMOS | Revo: «QI» 0–10 **estimado** del SQI medio; preferirlo a 111029 × 10 para mostrar la calidad |
| `RNFLHEMSUP` / `RNFLHEMINF` | 99OFTALMOS | RNFL peripapilar hemisferio superior / inferior (Revo) |
| `RNFLCLK01` … `RNFLCLK12` | 99OFTALMOS | RNFL por hora de reloj (Revo), **vista como en la foto de fondo**: 12 = superior; en OD las 3 son nasal, en OS las 3 son temporal (igual que el reporte del Revo) |
| `RNFLTSNIT000` … `RNFLTSNIT355` | 99OFTALMOS | perfil del anillo cada 5° por ángulo **anatómico**: 000 = temporal, 090 = superior, 180 = nasal, 270 = inferior. El Revo dibuja la curva empezando en nasal (N-S-T-I-N); el visor puede rotarla |
| `RNFLSD` | 99OFTALMOS | desviación estándar del perfil TSNIT («Desviación estándar» del Revo) |
| `111029` | DCM | SQI medio del cubo (escala 0–1), también en el grupo de disco |

La simetría entre ojos («Inter eye symmetry» del Revo) no va en el SR porque cada SR es de un ojo: el visor la
calcula como la correlación entre los perfiles `RNFLTSNIT*` de OD y OS. Copa V/H y disco V/H salen de los
diámetros (`CUPDIAMV`/`CUPDIAMH`, `DISCDIAMV`/`DISCDIAMH`).

Los códigos `131264`–`131268` **solo** aparecen en el grupo de disco. La capa de fibras de un cubo macular
nunca usa esos códigos.

### Biometría (sitio: Eye; grupo `Transducin-biometry-`)

| Código | Esquema | Unidad | Qué es |
|---|---|---|---|
| `251692002` | SCT | mm | longitud axial (promedio del equipo, MYOPI) |
| `422162007` | SCT | mm | CCT (promedio del equipo, MYOPI) |
| `363948008` | SCT | mm | profundidad de cámara anterior: córnea anterior → cristalino anterior (como el Revo) |
| `370959001` | SCT | mm | espesor del cristalino (solo tomas donde el equipo encontró el cristalino posterior) |
| `251713001` | SCT | mm | blanco a blanco (diámetro corneal horizontal). Revo: no se manda (el `.opt` solo trae el valor por defecto) |
| `PUPILD` | 99OFTALMOS | mm | diámetro pupilar |
| `ALSD`, `ACDSD`, `LTSD` | 99OFTALMOS | mm | SD muestral de AL, ACD y LT sobre las tomas válidas |
| `CCTSD` | 99OFTALMOS | um | SD muestral del CCT |
| `BIONSCANS` | 99OFTALMOS | 1 | tomas válidas usadas |
| `699664006` / `699662005` | SCT | [diop] | K1 / K2 como **potencia** (337.5 / radio). Solo si MYOPI las trae; antes iban en mm |
| `TOPOKM` | 99OFTALMOS | [diop] | Km anterior de la **topografía del mismo ojo y día** (el MYOPI del Revo trae las K vacías). Va en su propio grupo, `Transducin-biometry-K-<ojo>-<fecha>-Ktopo-YYYYMMDD_HHMMSS` (adquisición de la topografía usada), con 111069 si el TopoTQF de esa topografía no es 1 o falta. Sin K si su cilindro pasa de 8 D (medida rota). La topografía se busca en `SOCT.db` y la carpeta nativa del examen; si no, entre los `.opt` exportados |
| `KFLATAXIS` | 99OFTALMOS | deg | eje de la K plana de esa topografía, TABO 0–180 |
| `KTOPODAYS` | 99OFTALMOS | d | días entre la biometría y la topografía (hoy siempre 0: sólo se usa la del mismo día) |
| `699664006` / `699662005` desde la topografía | SCT | [diop] | Kf / Ks de la topografía **sólo con `TRANSDUCIN_BIO_TOPO_KFKS=1`** (apagado: frente al Revo quedan a ±1 D, no a ±0.25 D) y si MYOPI no trae K |

ACD y LT salen de las 10 tomas (`S0`…`S9`) y de la profundidad de cada ventana (`CEP`), con una recta sobre el
camino óptico calibrada con 8 ojos fáquicos de 6 pacientes: diferencias con el equipo ≤ 11 µm (ACD) y ≤ 5 µm (LT) por
toma. Solo entran las tomas válidas (las que el operador deja marcadas). Si el cristalino no aparece en la mitad de las
tomas válidas (LIO o afaquia) no se mandan ACD, LT ni la AL de las tomas: el tipo de ojo no está en el `.opt`. La
pupila usa una escala de cámara **deducida** (0.0986 mm/px); si el operador la edita, el valor editado no está en el
archivo. El «QI» del equipo se estima como 17.782 × media(TOMOSQIR, TOMOSQIC) − 5.299 (12 ojos, QI 2 a 10); con QI < 4
o sin tomas válidas el grupo lleva 111069. El «NG» que el equipo pone solo vive en su base, no en el .opt.

### Topografía corneal (sitio: Eye; grupo `Transducin-topography-`)

| Código | Esquema | Unidad | Qué es |
|---|---|---|---|
| `TOPOKM` | 99OFTALMOS | [diop] | Km anterior (SimK 337.5 / R, zona de 3 mm, promedio de todos los meridianos: 16 o 26) |
| `TOPOKPOST` | 99OFTALMOS | [diop] | K posterior media |
| `422162007` | SCT | mm | paquimetría central |

Si el equipo marcó la toma con «!» (`TopoTQF` ≠ 1) el grupo lleva `111069` (calidad subóptima). Kf, Ks, eje y
excentricidad **no se mandan**: todavía no se reproducen los del equipo (astigmatismo subestimado).
### C/D del Spectralis

El estudio de disco del Spectralis es un **círculo** de RNFL alrededor del nervio (`rnfl_circle`). El círculo
no pasa por dentro del disco, así que no hay copa que medir: **el SR del Spectralis no trae C/D y no lo va a
traer**. El archivo E2E tampoco guarda un C/D calculado por el equipo para este estudio. Un C/D del Spectralis
solo podría salir de un cubo ONH (ONH-RC / BMO-MRW), que hoy no se adquiere.

## Códigos viejos (SR anteriores a dic-2026)

| Viejo | Nuevo |
|---|---|
| `422453003` | `57109-1` |
| `422399008` | `57110-9` |
| `422995006` (promedio y sectores, disco y mácula, con el mismo código) | `131264`–`131268` (disco) o `MRNFL*` (mácula) |
| `363932005` | `247225001` |
| `363930007` | `370937003` |

En un SR viejo, para saber si `422995006` es disco o mácula hay que mirar el grupo (`TrackingIdentifier`)
o el sitio (`Optic nerve head` = disco); el que no lleva modificador superior/inferior es el global, pero
nasal y temporal tampoco lo llevaban, así que en un SR viejo **solo el primero sin modificador es fiable como
global**.
