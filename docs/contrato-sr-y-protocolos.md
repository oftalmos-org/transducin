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
| `MRNFLAVG`, `MRNFLSUP`, `MRNFLINF`, `MRNFLNAS`, `MRNFLTEMP` | 99OFTALMOS | capa de fibras **macular**: promedio y sectores |
| `MGCIPLAVG`, `MGCIPLSUP`, `MGCIPLINF`, `MGCIPLNAS`, `MGCIPLTEMP` | 99OFTALMOS | GCIPL macular |
| `MGCIPLMIN` | 99OFTALMOS | GCIPL mínimo foveal (Cirrus) |

### Disco (sitio: Optic nerve head)

| Código | Esquema | Qué es |
|---|---|---|
| `131264` | DCM | RNFL peripapilar **promedio (global)** |
| `131266` / `131265` / `131268` / `131267` | DCM | RNFL peripapilar superior / inferior / nasal / temporal |
| `247225001` | SCT | C/D (en Revo, razón de áreas; ADR-034) |
| `370937003` | SCT | C/D vertical |
| `HCDR`, `DISCAREA`, `RIMAREA`, `CUPVOL`, `CUPAREA`, … | 99OFTALMOS | resto de medidas de disco (ADR-034) |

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
| `TOPOKM` | 99OFTALMOS | [diop] | Km anterior (SimK 337.5 / R, zona de 3 mm, promedio de 16 meridianos) |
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
