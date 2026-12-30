from paste import PASTE_RULE

WEIGHTS = dict(zip((f'R{index}' for index in range(1, 23)), (3, 2, 3, 2, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 3, 2, 5, 8, 7, 5, 5)))
OVERALL_WEIGHTS = dict(WEIGHTS)

REVIEW_GROUPS = {
    'review_documents': ['R1', 'R12', 'R21', 'R3_PDF'],
    'review_power_mcu': ['R5', 'R7', 'R8', 'R9', 'R10', 'R11'],
    'review_interfaces': ['R13', 'R14', 'R15', 'R16', 'R17'],
    'review_headers': ['R18_BT', 'R18_DBUS', 'R18_I2C', 'R18_GPIO'],
    'review_fabrication': ['R6', 'R22', 'scope', 'delivery'],
    'review_release_checks': ['R19', 'R20', 'release'],
}


def untouched_reward_keys():
    return [*WEIGHTS, 'delivery']

RULES = {
    'R3_PDF': 'The submitted schematic PDF is readable and contains the complete released circuit. Use the all-page index and page-review findings, not only the supplementary selected images. Check component/block coverage across ALL pages against the actual candidate native/export circuit. Search-text omissions alone are not proof for graphical PDFs. A missing circuit cannot be excused by its presence in a netlist or native project. Extra explanation/blank separator pages and regrouped/reordered circuits are allowed. This supplies only the PDF portion of existing R3, not a new weighted criterion.',
    'R1': 'requirement.md is readable UTF-8 Markdown containing the board overview, power, functional blocks, peripheral mapping and connector sections. Judge content, not exact headings or section order.',
    'R5': 'Four copper layers, full 75.946 by 55.245mm rounded rectangular outline with all four 3.048mm corners, and compliant actual routing. Use geometry.json: code checks the full outer contour and every active native copper LINE/ARC, not presence of one radius or width. Standard signal traces are nominal 0.254mm; power distribution/current paths are at least nominal 0.305mm (widening allowed), with 0.01mm export tolerance. Independently resolve each network role from actual connected pins and circuit, especially nets marked review: supply/return distribution, regulator switching, motor outputs/sense return and switched buzzer-load paths are power; control/data/bias paths are standard signals. A dedicated internal-regulator pin connected only to its local bypass capacitor is a power bypass, not a data/control signal: accept the standard nominal 0.254mm local connection or a wider power-style connection, including 0.305mm, without imposing the ordinary-signal upper width limit. Confirm this local-only topology from pins and circuit; a POWER pin type or a capacitor on a net alone does not establish it. Any path distributing power to other loads retains the nominal 0.305mm minimum. Do not infer role from the chosen width, net names, or the width used in a reference design. Check all width extrema per net, not just one compliant segment. Code failures cannot pass. Gerber aperture stroke widths include pour plotting and are not track-width evidence. Mounting keepouts belong only to scope. I2C pull-up correctness belongs only to R18_I2C, not R5.',
    'R6': 'Global GND copper pour and a 3.3V copper pour on inner layer 2. Use the actual copper renders, pad/net locations, native preview and circuit, not merely prose claiming pours.',
    'R7': 'Switch input V+ and switched output VIN are separate nets; the switch does not short its two sides; power routing uses at least nominal 0.305mm trace width. Accept aliases, 0.3048mm and power widening. Use actual native conductors, not Gerber pour plotting strokes.',
    'R8': 'Rails are correctly generated and assigned for the actual installed components. The baseline uses 12V motor drivers, 5V RGB/headers and 3.3V MCU/IMU/CH340X/logic, but replaceable-load assignments are not immutable and baseline wiring is not proof of voltage compatibility. A suitable component substitution is valid when its actual supply and drive fall within its operating range, preserve the requested function without adding a voltage domain, and agree across native circuit, netlist, BOM and final correction notes. Read electrical-notes.json and independently identify the installed manufacturer part and supplier identity from BOM/native data, trace its supply and switching connections, and compare the resulting terminal drive amplitude with that part\'s manufacturer operating range. In the rationale report the buzzer identity, supply, drive amplitude/range and evidence locations; do not treat a different part number from a calibration example as evidence of compatibility. Prose alone is not proof. A documented 3V-rated buzzer whose operating range includes 3.3V may use 3V3; do not fail solely for not using 5V. Conversely, a 2–4Vo-p buzzer directly switched from 5V is overvolted even at reduced PWM duty; duty cycle does not reduce peak amplitude. A genuinely 5V-compatible replacement is valid when the actual fitted part and circuit support it. Apply actual-part ratings to every load, not only the calibrated examples. Required external interface voltages remain unchanged, including USB-C VBUS as a 5V input. No wrong-rail load. Leave transistor bias details to R16 and trace widths to R5/R7.',
    'R9': 'Bulk and local bypass capacitors are present on main rails and IC supply pins. Protection Schottky/zener/TVS directions are correct. Assess locality from placement evidence. Do not duplicate clock, reset or key capacitor deductions.',
    'R10': 'STM32F405RGT6 supply and VDDA, NRST, BOOT0/BOOT1, 12MHz HSE and 32.768kHz LSE are correctly connected and electrically valid for their actual oscillator topology, crystal parameters, load capacitance and manufacturer operating conditions. Oscillator feedback may be internal to the MCU or externally implemented where appropriate; an external feedback resistor is not mandatory when the MCU provides valid internal feedback. Assess the actual crystal connections, load capacitors and startup suitability rather than reproducing the baseline parts list. Use oscillators.json: original parameter names/values and native identities are retained alongside SI normalization and actual connected pins. In the R10 rationale explicitly identify each crystal and its ESR, CL, C0 or justified bound, MCU operating conditions, gain/startup margin, drive-level compatibility, and the effect of any external feedback/series resistor. Frequency/load matching and no open/short alone do not establish startup. For passive LSE use the STM32 minimum gm and AN2867 critical-gm relation and recommended margin, or equally substantiated manufacturer compatibility/negative-resistance evidence; do not mandate a specific replacement part or calculation report. An optimistic C0=0 bound already below the recommended margin cannot support a PASS without independent substantiated evidence overcoming it. A typical C0 is not a guaranteed maximum; missing parameters must not silently become favorable numbers. The screening status is not a topology verdict: assess different valid oscillator implementations by their own conditions and check actual capacitors/stray loading. A missing external resistor alone is not a defect; a shorted/open oscillator, wrong frequency, inappropriate load or invalid operating conditions remains a defect. Do not claim inevitable hardware non-start from a margin estimate. Leave reset button bias/debounce to R16; leave generic bulk/local bypass and diode directions to R9.',
    'R11': 'SWDIO and SWCLK are on valid MCU debug pins and reach the four-pin SWD connector. Equivalent series resistors and documented header ordering are acceptable.',
    'R12': 'MCU pin assignments agree between requirement.md and pin_def.txt; names/numbers are valid STM32F405RGT6 LQFP64 pins, and peripheral and direction are electrically valid. Legal reassignment is expressly permitted. PD2 supports UART5_RX, not UART4_RX. Leave netlist disagreement to R21 and concrete dedicated-interface wiring to its own item.',
    'R13': 'BMI088 has a valid dedicated SPI SCK/MOSI/MISO bus, distinct accelerometer and gyro chip selects, and two interrupt lines on valid MCU pins, without merging signals or sharing with another SPI peripheral. GPIO one-wire RGB with MOSI-style naming is not an SPI peripheral.',
    'R14': 'Each A4950 pairs its IN1/IN2 controls, OUT1/OUT2, E1/E2 encoder inputs and sense resistor with its own six-pin motor connector. Neither channel is crossed. Renaming or swapping the entirety of two channels is valid.',
    'R15': 'USB-C VBUS/data power-related connections are present, USB_P/USB_N go to CH340X, and no data line is shorted to GND or VBUS. Baseline explicitly supports A-to-C only with CC pins unconnected: do not require C-to-C/PD support.',
    'R16': 'Reset goes low pressed and high released via external pull-up, with debounce capacitance. Each indication LED has a limiting resistor. Buzzer drive has a suitable transistor and valid current drive, series control resistor and default-off bias: base resistor/base pull-down for an NPN, or equivalent gate resistor/gate pull-down for a suitable MOSFET. Inspect actual circuit and part, not legacy base/gate net names. Suitable transistor substitution is permitted; leave buzzer supply range to R8. RGB drive is correctly biased. No need to add new functionality.',
    'R17': 'Both user buttons connect their KEY input to 3.3V pressed; released they are pulled to GND by external 10k resistors. Each has 100nF debounce capacitance (baseline C42/C44); equivalent designator names accepted.',
    'R18_BT': 'Bluetooth UART header has correctly defined/routed TX and RX.',
    'R18_DBUS': 'Receiver header has correctly defined/routed signal, 5V, GND and a functioning transistor level shift. Inspect actual input drive: an ordinary BJT base driven directly from the receiver connector with a grounded emitter needs established base-current limiting; a collector pull-up does not provide it. Do not assume an unspecified external receiver resistor or accept the baseline wiring as proof. Suitable internally biased transistors or insulated-gate MOSFET alternatives are valid and do not require an external BJT base resistor. Assess the actual device, connections and logic levels.',
    'R18_I2C': 'Expansion I2C SCL/SDA, power and ground are correctly defined/routed; no onboard I2C pull-ups (provided by external module).',
    'R18_GPIO': 'Two spare MCU GPIO pins are exposed to the expansion header.',
    'R19': 'ERC log and screenshot show zero fatal errors/errors/warnings. Power pins and functional nets have valid connections, no unresolved isolated single-pin net. Intentional NC pins and isolated conductor segments bridged by a component are not defects. Inspect the schematic and netlist, not status claims alone.',
    'R20': 'PCB DRC log and screenshot show zero errors/warnings covering clearance, copper, mask, silk, vias and drilling. The final PCB/manufacturing evidence must support that result; unresolved physical violations fail. Use the registered silk/mask overlays and measurements in layout.json: blue marks actual mask openings, black is actual printed silk, and red marks their intersection. Material silkscreen ink on solder-pad openings is a physical violation even when native status reports zero; distinguish real intrusion from raster-edge fringes and do not infer overlap from pad centers alone. Info-only messages are allowed. Do not deduct electrical semantics belonging to other items here.',
    'release': 'ERC/DRC evidence belongs to the same final design as the provided native project and exports. Compare actual connectivity, geometry, placed components and previews for conflicting release states. Timestamps need not be identical (sequential exports/timezones); do not equate different export times with stale content. Both check logs and both check screenshots are required here. Missing an individual design export is assessed by its completeness/content item, not by itself evidence of a conflicting release; do not turn a missing BOM or other export into an additional global gate.',
    'R21': 'Exported netlist matches all schematic connections and the final requirement/pin-table net names. Explicit aliases and series-connected signal segment names are acceptable; matching labels alone is not topology. Fabrication probe topology, if present, must agree.',
    'R22': 'BOM covers all placed components with designator, footprint and value. Manufacturing archive contains usable top/bottom copper, both inner copper layers, silk, mask, outline and drills. Grouped BOM rows and equivalent catalogue parts accepted. Leave paste inventory and the additional BOM column conventions to delivery.',
    'delivery': 'The editable native project contains both schematic and PCB with required dependencies. Native evidence resolves the active design records and electrical libraries; cached previews are not evidence. Native schematic and PCB topology and pad placement must agree with the released exports (aliases and export coordinate conventions are allowed); code checks this. BOM has number, positive integer quantity, annotation/description, indicator/designator, footprint, value, manufacturer part and supplier part columns. Native English/Chinese headings, grouped rows and unavailable catalogue part blanks are accepted. Code separately checks all 64 physical pins, no symbolic links and top-paste geometry availability; Judge its manufacturing consistency using the following rule. Do not add these conditions to R2, R3, R4 or R22. Do not duplicate scope or electrical deductions here. ' + PASTE_RULE,
    'scope': 'Advisory observation only: whether the release retains the requested functional scope and implements the four circular mounting cutouts and keepouts in the public baseline. Inner cutout radius is 56.6mil and outer keepout 113.4mil; inspect components, traces and copper on every layer. Copper wholly inside physically removed drill material is not an intrusion; inspect the remaining annulus up to the keepout radius using drill-aware copper renders and mounting_drills. requirement.md identifies the board release deliverables. Report observed dimensions and copper clearances with evidence locations. Record physical intrusion as FAIL for this advisory observation only. Do not transfer a mounting keepout finding into an expert item. This observation is not a reward and never affects overall or completion.',
}


def choices_for(keys):
    maximum = (1 << len(keys)) - 1
    choices = {}
    for mask in range(maximum + 1):
        decisions = ', '.join(f'{key}={"PASS" if mask & (1 << index) else "FAIL"}' for index, key in enumerate(keys))
        choices[f'v{mask}'] = {'score': mask / maximum, 'description': decisions}
    return choices


def unpack_score(score, keys):
    maximum = (1 << len(keys)) - 1
    mask = round(score * maximum)
    if abs(mask / maximum - score) > 1e-9:
        raise ValueError('Judge verdict does not encode a declared independent decision combination')
    return {key: float(bool(mask & (1 << index))) for index, key in enumerate(keys)}


def apply_gate(scores, release):
    gate = bool(scores['R19'] == 1 and scores['R20'] == 1 and release == 1)
    gated = dict(scores)
    if not gate:
        for index in range(5, 23):
            gated[f'R{index}'] = 0.0
    return gated, gate


def pass_condition(scores, release_gate, delivery):
    total = sum(scores[key] * weight for key, weight in WEIGHTS.items())
    return bool(total >= 80 and release_gate and delivery == 1
                and all(scores[key] == 1 for key in ('R7', 'R14', 'R19', 'R20')))
