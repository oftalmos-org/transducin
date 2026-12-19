# transducin/clinical_data.py
# SPDX-License-Identifier: Apache-2.0
#
# Dataclass OCTClinicalData — contenedor de mediciones clínicas extraídas de
# archivos OCT propietarios. Es el contrato entre opt_extractor.py y sr_builder.py.
#
# extraction_confidence documenta la certeza de cada medición:
#   "confirmed" — extraído y validado del binario
#   "assumed"   — inferido sin validación completa (e.g., desde filename)
#   "unknown"   — no encontrado

from __future__ import annotations

from dataclasses import dataclass, field

# Mapa canónico study_type → etiqueta clínica (English, DICOM/highdicom conventions)
_STUDY_TYPE_LABEL: dict[str, str] = {
    "macular": "OCT Macular",
    "rnfl": "OCT RNFL",
    "optic_nerve": "OCT Optic Nerve",
    "angio": "OCTA",
    "hd_line": "OCT HD Line",
    "wide_field": "OCT Wide Field",
    "ultra_wide": "OCT Ultra-wide Field",
    "fundus": "Fundus Photography",
    "biometry": "Biometry",
    "anterior": "OCT Anterior Segment",
    "wide_3d": "OCT Widefield 3D",
    "ganglion_cell": "OCT Ganglion Cell",
    "visual_field": "Visual Field",
    "unknown": "OCT",
}
_LAT_LABEL: dict[str, str] = {"R": "OD", "L": "OS"}


def normalize_study_type(study_type: str) -> str:
    """Nombre canónico del tipo de estudio. «anterior_segment» (nombre viejo de TOPO/ANTERIOR) → «anterior»,
    que es lo que Gass lee en ProtocolName."""
    st = (study_type or "").strip().lower()
    return "anterior" if st == "anterior_segment" else st


def protocol_name(study_type: str) -> str:
    """Valor de ProtocolName (0018,1030): nunca vacío. Sin tipo conocido → «unknown»."""
    return normalize_study_type(study_type) or "unknown"


def study_description_label(study_type: str, laterality: str) -> str:
    """Genera StudyDescription clínica legible para DICOM.

    Ejemplos:
        study_description_label("macular", "R")      → "OCT Macular OD"
        study_description_label("optic_nerve", "L")  → "OCT Nervio Óptico OS"
        study_description_label("angio", "R")        → "OCTA OD"
        study_description_label("biometry", "")      → "Biometría"
    """
    label = _STUDY_TYPE_LABEL.get(normalize_study_type(study_type) or "unknown", "OCT")
    lat = _LAT_LABEL.get((laterality or "").upper(), "")
    return f"{label} {lat}".strip() if lat else label


@dataclass
class ETDRSGrid:
    """Grosor macular ETDRS 9 sectores (μm).

    Sectores: C=centro, S=superior, N=nasal, I=inferior, T=temporal
    Sufijos:  1=anillo interno (1-3mm), 2=anillo externo (3-6mm)
    """

    C: float | None = None  # Fovea central (1mm)
    S1: float | None = None
    N1: float | None = None
    I1: float | None = None
    T1: float | None = None
    S2: float | None = None
    N2: float | None = None
    I2: float | None = None
    T2: float | None = None

    # Revo: mínimo y máximo por sector (selector «Mínimo»/«Máximo» del equipo); clave = nombre del sector
    minimum: dict[str, float] | None = None
    maximum: dict[str, float] | None = None

    def has_data(self) -> bool:
        return any(v is not None for v in [self.C, self.S1, self.N1, self.I1, self.T1])


@dataclass
class RNFLSectors:
    """Grosor de capa de fibras nerviosas retinianas por sector (μm)."""

    global_avg: float | None = None
    superior: float | None = None
    inferior: float | None = None
    nasal: float | None = None
    temporal: float | None = None
    # Solo anillo peripapilar (Revo): hemisferios, horas de reloj y perfil TSNIT.
    hemi_superior: float | None = None
    hemi_inferior: float | None = None
    # 12 horas de reloj vistas como en la foto de fondo (12 = superior; en OD las 3 son nasal,
    # en OS las 3 son temporal). Índice 0 = hora 1 … índice 11 = hora 12.
    clock_hours: list[float | None] | None = None
    # Perfil del anillo por ángulo anatómico, cada TSNIT_STEP_DEG grados: 0 = temporal,
    # 90 = superior, 180 = nasal, 270 = inferior. Índice i = ángulo i × paso.
    tsnit: list[float | None] | None = None
    profile_sd: float | None = None  # desviación estándar del perfil TSNIT (µm)

    def has_data(self) -> bool:
        return self.global_avg is not None


TSNIT_STEP_DEG = 5  # 72 puntos por vuelta


@dataclass
class GanglionGrid:
    """Análisis ganglionar del Revo (vista «Ganglionar»): anillo elíptico alrededor de la fóvea.

    Radios 0.5 × 0.6 mm (interno) a 2.0 × 2.4 mm (externo), vertical × horizontal, con 6 sectores de 60°:
    S, SN, IN, I, IT, ST. ``minimum`` es el percentil 1 del anillo (reproduce el «Mínimo» del equipo).
    """

    average: float | None = None
    minimum: float | None = None
    S: float | None = None
    SN: float | None = None
    IN: float | None = None
    I: float | None = None  # nombre del sector, como en el reporte
    IT: float | None = None
    ST: float | None = None
    hemi_superior: float | None = None  # mitad superior del anillo (circulito S/I del Revo)
    hemi_inferior: float | None = None

    def has_data(self) -> bool:
        return self.average is not None


@dataclass
class OCTClinicalData:
    """Datos clínicos estructurados extraídos de un archivo OCT.

    Es el objeto central que fluye entre extractor → sr_builder → watcher.
    """

    # Identificación
    # ADR-026: el NOEL ID es un alias opcional. El PatientID DICOM efectivo es la
    # propiedad `patient_id` (noel_id → device_patient_id → ""); nunca se deriva del nombre.
    noel_id: str = ""  # Alias NOEL (JAHJ19870831), opcional
    device_patient_id: str = ""  # Identificador original de la fuente, sin modificar
    # Procedencia de device_patient_id: "device" (interno del archivo) | "filename"
    device_patient_id_source: str = "device"
    vendor: str = "optopol_revo"
    source_file: str = ""  # Path al .opt original (solo referencia)

    # Estudio
    study_date: str = ""  # YYYYMMDD
    study_time: str = ""  # HHMMSS
    acquisition_time: str = ""  # HHMMSS de esta toma (Revo: SOCT.db); "" = desconocida
    laterality: str = ""  # "L" | "R"
    study_type: str = ""  # "macular" | "rnfl" | "optic_nerve" | "anterior" |
    # "angio" | "hd_line" | "wide_field" | "ultra_wide" |
    # "fundus" | "biometry" | "unknown"

    # Datos paciente (pueden ser "" si no disponibles)
    patient_name: str = ""  # "APELLIDO APELLIDO_NOMBRE NOMBRE" del filename
    patient_dob: str = ""  # YYYYMMDD si disponible

    # Macular
    cmt_um: float | None = None  # Central Macular Thickness en μm
    etdrs_grid: ETDRSGrid | None = None

    # RNFL macular (mRNFL) — capa NFL en sectores maculares
    rnfl: RNFLSectors | None = None
    # mGCIPL — GCL+IPL, marcador ganglionar para glaucoma
    gcl_ipl: RNFLSectors | None = None
    gcl_avg_um: float | None = None  # mGCIPL global_avg (escalar conveniente)
    # Revo, vista «Ganglionar» (anillo elíptico, 6 sectores): NFL, GCL+IPL y GCC (NFL+GCL+IPL)
    mrnfl_grid: GanglionGrid | None = None
    # Revo, otras capas en la rejilla ETDRS: retina interna (ILM a INL/OPL), externa (INL/OPL a Bruch) y MZ/EZ-EPR
    inner_retina_grid: ETDRSGrid | None = None
    outer_retina_grid: ETDRSGrid | None = None
    ezrpe_grid: ETDRSGrid | None = None
    gcipl_grid: GanglionGrid | None = None
    gcc_grid: GanglionGrid | None = None
    cup_disc_ratio: float | None = None
    vcdr: float | None = None  # Vertical Cup/Disc Ratio (Cirrus ONH XML)
    disc_area_mm2: float | None = None  # Área del disco óptico (mm²)
    rim_area_mm2: float | None = None  # Área del anillo neuroretiniano (mm²)
    cup_vol_mm3: float | None = None  # Volumen de la copa (mm³)
    # Disco óptico con nombre explícito (Revo, ADR-034). En Revo cup_disc_ratio = razón de áreas.
    hcdr: float | None = None  # C/D horizontal
    cup_area_mm2: float | None = None  # Área de la copa (mm², proyección en-face)
    cup_depth_mean_mm: float | None = None  # Profundidad media de la copa (mm)
    cup_depth_max_mm: float | None = None  # Profundidad máxima de la copa (mm)
    disc_diam_h_mm: float | None = None  # Diámetro horizontal del disco (mm)
    disc_diam_v_mm: float | None = None  # Diámetro vertical del disco (mm)
    cup_diam_h_mm: float | None = None  # Diámetro horizontal de la copa (mm)
    cup_diam_v_mm: float | None = None  # Diámetro vertical de la copa (mm)
    rim_vol_mm3: float | None = None  # Volumen del borde sobre el plano de la copa (mm³)
    rim_disc_min: float | None = None  # Mínimo borde/disco
    ddls: int | None = None  # Disc Damage Likelihood Scale (1–10)
    cup_vh_ratio: float | None = None  # Copa: diámetro vertical / horizontal
    cup_method: str | None = None  # "dmarkers_plane" | "ilm_rim_threshold"
    low_quality: bool = False  # señal mala (QI NG del Revo): medidas marcadas «calidad subóptima» en el SR
    qi: int | None = None  # «QI» 0–10 del Revo, estimado del SQI medio (no se lee del archivo)
    sqi_mean: float | None = None  # SQI promedio del cubo (0–1); None si no disponible

    # Biometría (desde MYOPI JSON en archivos BMETR)
    axial_length_mm: float | None = None  # Longitud axial (mm)
    cct_um: float | None = None  # Grosor corneal central (µm)
    k1_mm: float | None = None  # Queratometría K1: radio plano (mm). El SR lo manda como potencia (D = 337.5 / R)
    k2_mm: float | None = None  # Queratometría K2: radio curvo (mm). El SR lo manda como potencia (D = 337.5 / R)
    # Biometría por toma (Revo: S0…S9 + CEP); promedio y SD muestral sobre las tomas válidas
    acd_mm: float | None = None  # Profundidad de cámara anterior (córnea anterior → cristalino), mm
    lens_thickness_mm: float | None = None  # Espesor del cristalino (mm)
    axial_length_sd_mm: float | None = None
    acd_sd_mm: float | None = None
    lens_thickness_sd_mm: float | None = None
    cct_sd_um: float | None = None
    biometry_n_valid: int | None = None  # tomas válidas usadas en promedios y SD
    wtw_mm: float | None = None  # Blanco a blanco (mm). Revo: no se llena, el .opt solo trae el valor por defecto
    pupil_mm: float | None = None  # Diámetro pupilar (misma escala deducida)
    # K de la biometría tomada de la topografía del mismo ojo (el MYOPI del Revo trae las K vacías)
    bio_topo_km_d: float | None = None  # Km anterior (D)
    bio_topo_kf_d: float | None = None  # K plana (D); al SR solo con TRANSDUCIN_BIO_TOPO_KFKS=1
    bio_topo_ks_d: float | None = None  # K curva (D); ídem
    bio_topo_axis_deg: float | None = None  # eje de la K plana (TABO 0–180)
    bio_topo_source: str = ""  # adquisición de la topografía usada, «YYYYMMDD_HHMMSS» (u otra marca si no hay hora)
    bio_topo_days: int | None = None  # días entre biometría y topografía (0 = mismo día)
    bio_topo_tqf: int | None = None  # TopoTQF de esa topografía (≠ 1 o ausente: K con calidad subóptima)

    # Topografía corneal (Revo, tipo «anterior» con TOPOCOREL)
    topo_km_d: float | None = None  # Km anterior (D), SimK 337.5/R, zona de 3 mm
    topo_kpost_d: float | None = None  # K posterior media (D)
    topo_cct_um: float | None = None  # Paquimetría central (µm)
    topo_tqf: int | None = None  # TopoTQF del equipo: 1 = Ok, 2 = «!» (≠ 1 marca low_quality)

    # Equipo de adquisición
    device_serial: str = ""  # Número de serie del equipo (si disponible)

    # Confianza y trazabilidad
    extraction_confidence: str = "unknown"  # "confirmed" | "assumed" | "unknown"
    confidence_notes: list[str] = field(default_factory=list)
    # Razón diagnóstica cuando cmt_um es None en un estudio macular
    # "bottom_zero"   — capa BOTTOM presente pero en ceros (drusen, fibrosis sub-RPE)
    # "sqi_low"       — SQI por debajo del umbral mínimo (imagen de baja calidad)
    # "dims_unknown"  — dimensiones del cubo no reconocidas
    # "layer_missing" — chunk BM y BOTTOM ausentes del archivo
    # "fovea_not_centered" — escaneo ancho que incluye el disco: el centro del volumen no es la fóvea
    # "not_macular"   — study_type != macular (CMT no aplica)
    cmt_failure_reason: str | None = None

    # Procedencia del valor medido (independiente de extraction_confidence):
    #   "vendor_reported" | "vendor_contour_derived" | "independently_computed" | "manually_entered"
    # "" = no declarada (adapters anteriores). Un espesor calculado por Transducin a partir
    # de contornos del fabricante es "vendor_contour_derived", NO una medida del fabricante.
    measurement_provenance: str = ""

    def add_note(self, note: str) -> None:
        self.confidence_notes.append(note)

    @property
    def patient_id(self) -> str:
        """PatientID DICOM efectivo (ADR-026): NOEL explícito → identificador de la fuente → vacío.

        Es una propiedad derivada porque watchers y conversores asignan `noel_id`
        después de `extract()`; así nunca queda desfasada.
        """
        return (self.noel_id or "").strip() or (self.device_patient_id or "").strip()

    @property
    def patient_id_source(self) -> str:
        """Procedencia de `patient_id`: "noel" | "device" | "filename" | "none"."""
        if (self.noel_id or "").strip():
            return "noel"
        if (self.device_patient_id or "").strip():
            return "filename" if self.device_patient_id_source == "filename" else "device"
        return "none"

    def has_measurements(self) -> bool:
        """True si hay al menos una medición clínica."""
        return any(
            [
                self.cmt_um is not None,
                self.etdrs_grid is not None and self.etdrs_grid.has_data(),
                self.rnfl is not None and self.rnfl.has_data(),
                self.gcl_ipl is not None and self.gcl_ipl.has_data(),
                any(g is not None and g.has_data() for g in (self.mrnfl_grid, self.gcipl_grid, self.gcc_grid)),
                self.cup_disc_ratio is not None,
                self.vcdr is not None,
                self.disc_area_mm2 is not None,
                self.axial_length_mm is not None,
                self.cct_um is not None,
                self.k1_mm is not None,
                self.k2_mm is not None,
                self.acd_mm is not None,
                self.lens_thickness_mm is not None,
                self.wtw_mm is not None,
                self.bio_topo_km_d is not None,
                self.topo_km_d is not None,
                self.topo_kpost_d is not None,
                self.topo_cct_um is not None,
                # Resto de medidas de disco que el SR también escribe (ADR-034)
                any(
                    getattr(self, f) is not None
                    for f in (
                        "rim_area_mm2",
                        "cup_vol_mm3",
                        "hcdr",
                        "cup_area_mm2",
                        "cup_depth_mean_mm",
                        "cup_depth_max_mm",
                        "disc_diam_h_mm",
                        "disc_diam_v_mm",
                        "cup_diam_h_mm",
                        "cup_diam_v_mm",
                        "rim_vol_mm3",
                        "rim_disc_min",
                        "ddls",
                        "cup_vh_ratio",
                    )
                ),
            ]
        )


@dataclass
class VisualFieldPoint:
    """Sensibilidad umbral en un punto del campo visual (dB)."""

    x_deg: float  # posición horizontal en grados (+ = temporal)
    y_deg: float  # posición vertical en grados (+ = superior)
    threshold_db: float | None = None  # sensibilidad umbral (dB)
    total_dev_db: float | None = None  # Total Deviation vs normativa
    pattern_dev_db: float | None = None  # Pattern Deviation vs normativa


@dataclass
class VisualFieldData:
    """Resultados de un examen de campo visual estático (PTS 925 / Humphrey).

    Pensado para mapear a DICOM 1.2.840.10008.5.1.4.1.1.80
    y al SR TID 6002 (Supplement 247 Visual Field Key Measurements).
    """

    # Identificación del estudio
    noel_id: str = ""
    laterality: str = ""  # "L" | "R"
    study_date: str = ""  # YYYYMMDD
    patient_name: str = ""
    patient_dob: str = ""

    # Parámetros del test
    test_pattern: str = ""  # "24-2" | "30-2" | "10-2" | "Macula"
    strategy: str = ""  # "SITA Standard" | "SITA Fast" | "Full Threshold"
    fixation_target: str = ""  # "Central" | "Blind spot"
    stimulus_size: str = ""  # "III" | "V"

    # Índices globales (los más clínicamente relevantes)
    md_db: float | None = None  # Mean Deviation (dB) — negativo = peor
    psd_db: float | None = None  # Pattern Standard Deviation (dB)
    vfi_pct: float | None = None  # Visual Field Index (%)
    ght: str | None = None  # Glaucoma Hemifield Test ("Within Normal Limits", etc.)

    # Puntos individuales (54 para 24-2, 76 para 30-2)
    points: list[VisualFieldPoint] = field(default_factory=list)

    # Calidad
    fixation_losses: float | None = None  # fracción (0.0–1.0)
    false_pos_pct: float | None = None
    false_neg_pct: float | None = None
    foveal_threshold_db: float | None = None

    # Metadatos
    device_serial: str = ""
    software_version: str = ""
    source_file: str = ""
    extraction_confidence: str = "unknown"  # "confirmed" | "assumed" | "unknown"
    notes: list[str] = field(default_factory=list)

    def has_data(self) -> bool:
        return self.md_db is not None or len(self.points) > 0
