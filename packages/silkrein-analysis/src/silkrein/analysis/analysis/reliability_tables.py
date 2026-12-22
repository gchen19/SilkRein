"""MIL-HDBK-217F Notice 2, Appendix A (parts count) — the rows this repo vendors.

**Source.** MIL-HDBK-217F Notice 2, 28 February 1995, "Reliability Prediction
of Electronic Equipment", Appendix A "Parts Count Reliability Prediction",
pages A-1 … A-11. A US DoD handbook: public domain, distribution unlimited.
Read from the scanned change-notice PDF (80 pages, SHA-256
``ce2c9a999f43c2219af508276e4feea877a39ba955785c48590a5cb21140aa56``; the copy
EverySpec serves is the same scan with a stamp). Every generic failure rate
below was read off the page image at the scan's native 400 dpi and then
compared with an independent transcription (the Reliability Analytics
parts-count calculator's "base failure rate" for the same row and
environment): the two agree on all 252 values (84 rows x 3 environments). The
quality factors were read from the same page images (A-4, A-6, A-7, A-8,
A-11). Nothing in this file was typed from memory.

**What is NOT here, on purpose.**

* Only the three ground environments — ``GB`` (ground benign), ``GF`` (ground
  fixed), ``GM`` (ground mobile). The handbook tabulates eleven more (naval,
  airborne, space, missile, cannon launch); they were not transcribed, so the
  tool refuses them by name rather than guessing.
* Only the generic rows a PCB bill of materials actually meets. Hybrids have
  no generic rate in the handbook at all (page A-1). Tubes, lasers, rotating
  devices, meters, lamps, microwave and GaAs parts are not vendored.
* The circuit-board and solder-connection rows (sections 16 and 17). Their
  defaults assume a specific board (page A-10 note 7), so a parts-count total
  from this file is the *components*, not the assembly.
* Telcordia SR-332, IEC 61709, IEC TR 62380 and FIDES. Those are licensed
  documents; their tables may not be reproduced here.

Units: failures per 10^6 hours (FPMH). 1 FPMH = 1000 FIT.
"""
from __future__ import annotations

STANDARD = {
    "name": "MIL-HDBK-217F Notice 2",
    "date": "1995-02-28",
    "method": "parts count (Appendix A)",
    "equation": "lambda_equip = sum_i N_i * lambda_g,i * pi_Q,i   "
                "(Appendix A, Equation 1, page A-1)",
    "units": "failures per 10^6 hours (FPMH); 1 FPMH = 1000 FIT",
    "status": "public domain (US DoD handbook, distribution unlimited); "
              "'for guidance only', not maintained since 1995",
    "document_sha256":
        "ce2c9a999f43c2219af508276e4feea877a39ba955785c48590a5cb21140aa56",
    "learning_factor": "pi_L = 1.0 assumed for microcircuits (device type in "
                       "production >= 2 years, page A-4)",
}

ENVIRONMENTS: dict[str, str] = {
    "GB": "ground, benign",
    "GF": "ground, fixed",
    "GM": "ground, mobile",
}

#: Tabulated in Appendix A but not transcribed into this file.
ENVIRONMENTS_NOT_VENDORED: tuple[str, ...] = (
    "NS", "NU", "AIC", "AIF", "AUC", "AUF", "ARW", "SF", "MF", "ML", "CL")


def _row(family, section, page, label, gb, gf, gm, defaults=""):
    return {"family": family, "section": section, "page": page,
            "label": label, "defaults": defaults,
            "lambda_g": {"GB": gb, "GF": gf, "GM": gm}}


_IC = "pi_T at the table's default T_J (GB 50, GF 60, GM 65 degC), pi_L = 1"
_SEMI = "default T_J GB 50, GF 60, GM 65 degC; stresses per page A-12"
_RES = ("default T_A GB 30, GF 40, GM 45 degC; 0.5 W dissipation "
        "(page A-7 note 3)")
_CAP = ("default T_A GB 30, GF 40, GM 45 degC; voltage stress 0.4 "
        "(page A-8 note 3)")
_MISC = "default T_A GB 30, GF 40, GM 45 degC"

#: category key -> generic failure rate row.
GENERIC: dict[str, dict] = {
    # --- microcircuits, page A-2 (section 5.1) -----------------------------
    "ic_bipolar_digital_100_gates": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar gate/logic array, digital, 1-100 gates (16 pin DIP)",
        .0036, .012, .024, _IC),
    "ic_bipolar_digital_1k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar gate/logic array, digital, 101-1000 gates (24 pin DIP)",
        .0060, .020, .038, _IC),
    "ic_bipolar_digital_3k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar gate/logic array, digital, 1001-3000 gates (40 pin DIP)",
        .011, .035, .066, _IC),
    "ic_bipolar_digital_10k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar gate/logic array, digital, 3001-10,000 gates (128 pin PGA)",
        .033, .12, .22, _IC),
    "ic_bipolar_digital_30k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar gate/logic array, digital, 10,000-30,000 gates (180 pin PGA)",
        .052, .17, .33, _IC),
    "ic_bipolar_digital_60k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar gate/logic array, digital, 30,000-60,000 gates (224 pin PGA)",
        .075, .23, .44, _IC),
    "ic_bipolar_linear_100_transistors": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar linear, 1-100 transistors (14 pin DIP)",
        .0095, .024, .039, _IC),
    "ic_bipolar_linear_300_transistors": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar linear, 101-300 transistors (18 pin DIP)",
        .017, .041, .065, _IC),
    "ic_bipolar_linear_1k_transistors": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar linear, 301-1000 transistors (24 pin DIP)",
        .033, .074, .11, _IC),
    "ic_bipolar_linear_10k_transistors": _row(
        "microcircuit", "5.1", "A-2",
        "Bipolar linear, 1001-10,000 transistors (40 pin DIP)",
        .050, .12, .18, _IC),
    "ic_mos_digital_100_gates": _row(
        "microcircuit", "5.1", "A-2",
        "MOS gate/logic array, digital, 1-100 gates (16 pin DIP)",
        .0057, .015, .027, _IC),
    "ic_mos_digital_1k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "MOS gate/logic array, digital, 101-1000 gates (24 pin DIP)",
        .010, .026, .045, _IC),
    "ic_mos_digital_3k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "MOS gate/logic array, digital, 1001-3000 gates (40 pin DIP)",
        .019, .047, .080, _IC),
    "ic_mos_digital_10k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "MOS gate/logic array, digital, 3001-10,000 gates (128 pin PGA)",
        .049, .14, .25, _IC),
    "ic_mos_digital_30k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "MOS gate/logic array, digital, 10,001-30,000 gates (180 pin PGA)",
        .084, .22, .39, _IC),
    "ic_mos_digital_60k_gates": _row(
        "microcircuit", "5.1", "A-2",
        "MOS gate/logic array, digital, 30,000-60,000 gates (224 pin PGA)",
        .13, .31, .53, _IC),
    "ic_mos_linear_100_transistors": _row(
        "microcircuit", "5.1", "A-2",
        "MOS linear, 1-100 transistors (14 pin DIP)",
        .0095, .024, .039, _IC),
    "ic_mos_linear_300_transistors": _row(
        "microcircuit", "5.1", "A-2",
        "MOS linear, 101-300 transistors (18 pin DIP)",
        .017, .041, .065, _IC),
    "ic_mos_linear_1k_transistors": _row(
        "microcircuit", "5.1", "A-2",
        "MOS linear, 301-1000 transistors (24 pin DIP)",
        .033, .074, .11, _IC),
    "ic_mos_linear_10k_transistors": _row(
        "microcircuit", "5.1", "A-2",
        "MOS linear, 1001-10,000 transistors (40 pin DIP)",
        .05, .12, .18, _IC),
    "ic_mos_microprocessor_8bit": _row(
        "microcircuit", "5.1", "A-2",
        "MOS microprocessor, up to 8 bits (40 pin DIP)",
        .048, .089, .13, _IC),
    "ic_mos_microprocessor_16bit": _row(
        "microcircuit", "5.1", "A-2",
        "MOS microprocessor, up to 16 bits (64 pin PGA)",
        .093, .17, .24, _IC),
    "ic_mos_microprocessor_32bit": _row(
        "microcircuit", "5.1", "A-2",
        "MOS microprocessor, up to 32 bits (128 pin PGA)",
        .19, .34, .49, _IC),
    # --- microcircuits, page A-3 (section 5.2) -----------------------------
    "ic_mos_eeprom_16k": _row(
        "microcircuit", "5.2", "A-3",
        "MOS PROM/UVEPROM/EEPROM/EAPROM, up to 16K (24 pin DIP)",
        .0049, .018, .036, _IC),
    "ic_mos_eeprom_64k": _row(
        "microcircuit", "5.2", "A-3",
        "MOS PROM/UVEPROM/EEPROM/EAPROM, 16K-64K (28 pin DIP)",
        .0061, .022, .044, _IC),
    "ic_mos_eeprom_256k": _row(
        "microcircuit", "5.2", "A-3",
        "MOS PROM/UVEPROM/EEPROM/EAPROM, 64K-256K (28 pin DIP)",
        .0072, .024, .046, _IC),
    "ic_mos_eeprom_1m": _row(
        "microcircuit", "5.2", "A-3",
        "MOS PROM/UVEPROM/EEPROM/EAPROM, 256K-1 MB (40 pin DIP)",
        .012, .038, .071, _IC),
    "ic_mos_sram_16k": _row(
        "microcircuit", "5.2", "A-3",
        "MOS/BiMOS SRAM, up to 16K (18 pin DIP)",
        .0079, .022, .038, _IC),
    "ic_mos_sram_64k": _row(
        "microcircuit", "5.2", "A-3",
        "MOS/BiMOS SRAM, 16K-64K (22 pin DIP)",
        .014, .034, .057, _IC),
    "ic_mos_sram_256k": _row(
        "microcircuit", "5.2", "A-3",
        "MOS/BiMOS SRAM, 64K-256K (24 pin DIP)",
        .023, .053, .084, _IC),
    "ic_mos_sram_1m": _row(
        "microcircuit", "5.2", "A-3",
        "MOS/BiMOS SRAM, 256K-1 MB (28 pin DIP)",
        .043, .092, .14, _IC),
    # --- discrete semiconductors, pages A-5 / A-6 --------------------------
    "diode_general_purpose": _row(
        "discrete", "6.1", "A-5", "Diode, general purpose analog",
        .0036, .028, .049, _SEMI),
    "diode_switching": _row(
        "discrete", "6.1", "A-5", "Diode, switching",
        .00094, .0075, .013, _SEMI),
    "diode_fast_recovery_rectifier": _row(
        "discrete", "6.1", "A-5", "Diode, fast recovery power rectifier",
        .023, .19, .32, _SEMI),
    "diode_power_rectifier_schottky": _row(
        "discrete", "6.1", "A-5", "Diode, power rectifier / Schottky power",
        .0028, .022, .039, _SEMI),
    "diode_tvs_varistor": _row(
        "discrete", "6.1", "A-5", "Diode, transient suppressor / varistor",
        .0029, .023, .040, _SEMI),
    "diode_zener_reference": _row(
        "discrete", "6.1", "A-5",
        "Diode, voltage reference/regulator (avalanche and Zener)",
        .0033, .024, .039, _SEMI),
    "thyristor_scr": _row(
        "discrete", "6.10", "A-5", "Thyristor / SCR",
        .0025, .020, .034, _SEMI),
    "transistor_bjt": _row(
        "discrete", "6.3", "A-5", "Transistor, NPN/PNP (f < 200 MHz)",
        .00015, .0011, .0017, _SEMI),
    "transistor_bjt_power": _row(
        "discrete", "6.3", "A-5", "Transistor, power NPN/PNP (f < 200 MHz)",
        .0057, .042, .069, _SEMI),
    "transistor_fet": _row(
        "discrete", "6.4", "A-5", "Transistor, Si FET (f <= 400 MHz)",
        .014, .099, .16, _SEMI),
    "opto_photodetector": _row(
        "discrete", "6.11", "A-6", "Opto-electronics, photodetector",
        .011, .029, .13, _SEMI),
    "opto_isolator": _row(
        "discrete", "6.11", "A-6", "Opto-electronics, opto-isolator",
        .027, .070, .31, _SEMI),
    "led": _row(
        "discrete", "6.11", "A-6", "Opto-electronics, emitter (LED)",
        .00047, .0012, .0056, _SEMI),
    # --- resistors, page A-7 (section 9.1) ---------------------------------
    "resistor_composition": _row(
        "resistor", "9.1", "A-7", "Resistor, composition (RC, MIL-R-11)",
        .0022, .011, .051, _RES),
    "resistor_film": _row(
        "resistor", "9.1", "A-7",
        "Resistor, film (RL / RN, MIL-R-22684 / MIL-R-10509)",
        .0037, .016, .07, _RES),
    "resistor_film_chip": _row(
        "resistor", "9.1", "A-7", "Resistor, film, chip (RM, MIL-R-55342)",
        .0037, .016, .07, _RES),
    "resistor_film_power": _row(
        "resistor", "9.1", "A-7", "Resistor, film, power (RD, MIL-R-11804)",
        .010, .041, .16, "default T_A GB 30, GF 40, GM 45 degC; 8 W "
                         "(page A-7 note 3)"),
    "resistor_network": _row(
        "resistor", "9.1", "A-7", "Resistor, film, network (RZ, MIL-R-83401)",
        .0016, .0084, .038, _RES),
    "resistor_wirewound_accurate": _row(
        "resistor", "9.1", "A-7", "Resistor, wirewound, accurate (RB, MIL-R-93)",
        .0024, .010, .044, _RES),
    "resistor_wirewound_power": _row(
        "resistor", "9.1", "A-7", "Resistor, wirewound, power (RW, MIL-R-26)",
        .0085, .038, .16, "default T_A GB 30, GF 40, GM 45 degC; 8 W "
                          "(page A-7 note 3)"),
    "thermistor": _row(
        "resistor", "9.1", "A-7", "Thermistor (RTH, MIL-R-23648)",
        .0014, .0058, .023, _RES),
    "resistor_variable_nonwirewound": _row(
        "resistor", "9.1", "A-7",
        "Resistor, nonwirewound, variable (RJ, MIL-R-22097)",
        .0037, .016, .068, _RES),
    # --- capacitors, page A-8 (section 10.1) -------------------------------
    "capacitor_plastic_film": _row(
        "capacitor", "10.1", "A-8",
        "Capacitor, paper/plastic film (CQ, MIL-C-19978)",
        .00070, .0084, .018, _CAP),
    "capacitor_metallized_plastic": _row(
        "capacitor", "10.1", "A-8",
        "Capacitor, metallized plastic (CRH, MIL-C-83421)",
        .00070, .0084, .018, _CAP),
    "capacitor_mica": _row(
        "capacitor", "10.1", "A-8", "Capacitor, mica, dipped (CM, MIL-C-5)",
        .00057, .0088, .022, _CAP),
    "capacitor_ceramic": _row(
        "capacitor", "10.1", "A-8",
        "Capacitor, ceramic, general purpose (CK, MIL-C-11015)",
        .0017, .026, .064, _CAP),
    "capacitor_ceramic_temp_comp": _row(
        "capacitor", "10.1", "A-8",
        "Capacitor, ceramic, temperature compensating (CC, MIL-C-20)",
        .0017, .026, .064, _CAP),
    "capacitor_ceramic_chip": _row(
        "capacitor", "10.1", "A-8",
        "Capacitor, ceramic chip (CDR, MIL-C-55681)",
        .0035, .053, .13, _CAP),
    "capacitor_tantalum_solid": _row(
        "capacitor", "10.1", "A-8",
        "Capacitor, tantalum, solid (CSR, MIL-C-39003)",
        .0014, .017, .037, _CAP),
    "capacitor_tantalum_chip": _row(
        "capacitor", "10.1", "A-8",
        "Capacitor, tantalum, chip (CWR, MIL-C-55365)",
        .00014, .0016, .0036, _CAP),
    "capacitor_aluminum_electrolytic": _row(
        "capacitor", "10.1", "A-8",
        "Capacitor, aluminum oxide (CU, MIL-C-39018)",
        .0013, .019, .047, _CAP),
    # --- inductive, electromechanical, misc, pages A-9 / A-10 --------------
    "transformer_switching": _row(
        "inductive", "11.1", "A-9", "Transformer, switching (MIL-T-21038)",
        .00061, .0042, .0090, _MISC),
    "transformer_flyback": _row(
        "inductive", "11.1", "A-9", "Transformer, flyback (MIL-T-27)",
        .0058, .040, .085, _MISC),
    "transformer_audio": _row(
        "inductive", "11.1", "A-9", "Transformer, audio (MIL-T-27)",
        .015, .10, .22, _MISC),
    "transformer_power": _row(
        "inductive", "11.1", "A-9", "Transformer, power (MIL-T-27)",
        .053, .36, .77, _MISC),
    "transformer_rf": _row(
        "inductive", "11.1", "A-9", "Transformer, RF (MIL-T-55631)",
        .14, .96, 2.0, _MISC),
    "inductor_fixed": _row(
        "inductive", "11.2", "A-9",
        "Coil, fixed inductor or choke (MIL-C-15305, MIL-C-39010)",
        .000032, .00022, .00047, _MISC),
    "relay_general_purpose": _row(
        "relay_mechanical", "13.1", "A-9",
        "Relay, general purpose (balanced armature)",
        .049, .12, 1.0, "rated temp 125 degC, SPST, resistive load, S = 0.5, "
                        "10 cycles/hour (page A-10 note 4)"),
    "relay_solid_state": _row(
        "relay_solid_state", "13.2", "A-9", "Relay, solid state, all",
        .029, .087, .35, _MISC),
    "switch_dip": _row(
        "switch", "14.1", "A-9", "Switch, dual in-line package",
        .00012, .00036, .0022, "SPST (page A-10 note 5)"),
    "switch_pushbutton": _row(
        "switch", "14.1", "A-9", "Switch, pushbutton",
        .10, .30, 1.8, "SPST (page A-10 note 5)"),
    "switch_rocker": _row(
        "switch", "14.1", "A-9", "Switch, rocker",
        .023, .069, .41, "SPST (page A-10 note 5)"),
    "switch_rotary": _row(
        "switch", "14.1", "A-9", "Switch, rotary",
        .11, .33, 2.0, "SPST (page A-10 note 5)"),
    "switch_toggle": _row(
        "switch", "14.1", "A-9", "Switch, toggle",
        .10, .30, 1.8, "SPST (page A-10 note 5)"),
    "connector_circular": _row(
        "connector", "15.1", "A-9", "Connector, circular",
        .0011, .0013, .011, "pi_K = 1 (page A-10 note 6)"),
    "connector_card_edge": _row(
        "connector", "15.1", "A-9", "Connector, PCB card edge",
        .044, .052, .45, "pi_K = 1 (page A-10 note 6)"),
    "connector_rectangular": _row(
        "connector", "15.1", "A-9", "Connector, rectangular",
        .050, .060, .52, "pi_K = 1 (page A-10 note 6)"),
    "connector_rf_coaxial": _row(
        "connector", "15.1", "A-9", "Connector, RF coaxial",
        .00045, .00053, .0046, "pi_K = 1 (page A-10 note 6)"),
    "connector_telephone": _row(
        "connector", "15.1", "A-9", "Connector, telephone",
        .0082, .0097, .085, "pi_K = 1 (page A-10 note 6)"),
    "ic_socket": _row(
        "socket", "15.2", "A-9", "IC socket (DIP, SIP, PGA)",
        .0035, .011, .049, "40 pins (page A-10 note 6)"),
    "crystal": _row(
        "crystal", "19.1", "A-10", "Quartz crystal (MIL-C-3098)",
        .032, .096, .32, "50 MHz (page A-10 note 8)"),
    "filter_ceramic_ferrite": _row(
        "filter", "21.1", "A-10",
        "Electronic filter, ceramic-ferrite (MIL-F-15733)",
        .022, .044, .13, _MISC),
    "fuse": _row(
        "fuse", "22.1", "A-10", "Fuse", .010, .020, .080, _MISC),
}

#: family -> {level: pi_Q}. Each table's page is in ``QUALITY_SOURCE``.
QUALITY: dict[str, dict[str, float]] = {
    "microcircuit": {"class_s": 0.25, "class_b": 1.0, "class_b1": 2.0,
                     "commercial": 10.0},
    "discrete": {"jantxv": 0.70, "jantx": 1.0, "jan": 2.4, "lower": 5.5,
                 "plastic": 8.0},
    "resistor": {"s": 0.030, "r": 0.10, "p": 0.30, "m": 1.0,
                 "mil_spec": 3.0, "lower": 10.0},
    "capacitor": {"d": 0.001, "c": 0.01, "s": 0.030, "r": 0.10, "p": 0.30,
                  "m": 1.0, "l": 1.5, "mil_spec": 3.0, "lower": 10.0},
    "inductive": {"mil_spec": 1.0, "non_mil": 3.0},
    "relay_mechanical": {"mil_spec": 1.5, "non_mil": 2.9},
    "relay_solid_state": {"mil_spec": 1.0, "non_mil": 1.9},
    "switch": {"mil_spec": 1.0, "non_mil": 2.0},
    "connector": {"mil_spec": 1.0, "non_mil": 2.0},
    "socket": {"mil_spec": 0.3, "non_mil": 1.0},
    "crystal": {"mil_spec": 1.0, "non_mil": 2.1},
    "filter": {"mil_spec": 1.0, "non_mil": 2.9},
    # Page A-11 lists fuses as N/A in every column: no quality factor applies.
    "fuse": {"not_applicable": 1.0},
}

QUALITY_SOURCE: dict[str, str] = {
    "microcircuit": "page A-4, 'Quality Factors - pi_Q' (commercial = 'Other "
                    "Commercial or Unknown Screening Levels', pi_Q = 10)",
    "discrete": "page A-6, 'Discrete Semiconductor Quality Factors - pi_Q', "
                "row 'Non-RF Devices / Opto-Electronics'",
    "resistor": "page A-7, quality row under the resistor table",
    "capacitor": "page A-8, quality row under the capacitor table "
                 "(level 's' is the table's 'S, B' column)",
    "inductive": "page A-11, 'pi_Q Factor for Use with Section 11-22 Devices'",
    "relay_mechanical": "page A-11, row 13.1",
    "relay_solid_state": "page A-11, row 13.2",
    "switch": "page A-11, row 14.1",
    "connector": "page A-11, row 15.1",
    "socket": "page A-11, row 15.2",
    "crystal": "page A-11, row 19.1",
    "filter": "page A-11, row 21.1",
    "fuse": "page A-11, row 22.1 (N/A: no quality factor)",
}

#: Named presets: family -> level. ``commercial`` is the handbook's own bottom
#: rung for each family — what an unscreened commercial part gets.
QUALITY_PRESETS: dict[str, dict[str, str]] = {
    "commercial": {
        "microcircuit": "commercial", "discrete": "plastic",
        "resistor": "lower", "capacitor": "lower", "inductive": "non_mil",
        "relay_mechanical": "non_mil", "relay_solid_state": "non_mil",
        "switch": "non_mil", "connector": "non_mil", "socket": "non_mil",
        "crystal": "non_mil", "filter": "non_mil", "fuse": "not_applicable",
    },
    "mil_spec": {
        "microcircuit": "class_b", "discrete": "jan",
        "resistor": "mil_spec", "capacitor": "mil_spec",
        "inductive": "mil_spec", "relay_mechanical": "mil_spec",
        "relay_solid_state": "mil_spec", "switch": "mil_spec",
        "connector": "mil_spec", "socket": "mil_spec", "crystal": "mil_spec",
        "filter": "mil_spec", "fuse": "not_applicable",
    },
}

__all__ = ["ENVIRONMENTS", "ENVIRONMENTS_NOT_VENDORED", "GENERIC", "QUALITY",
           "QUALITY_PRESETS", "QUALITY_SOURCE", "STANDARD"]
