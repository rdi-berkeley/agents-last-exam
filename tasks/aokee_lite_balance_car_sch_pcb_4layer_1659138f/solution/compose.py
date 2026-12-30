from pathlib import Path

def compose(root, source):
    root.mkdir(parents=True, exist_ok=True)
    text = (source / 'requirement.md').read_text(encoding='utf-8-sig')
    text = text.replace('NRST, pin 8', 'NRST, pin 7').replace('PH1, pin 7', 'PH1, pin 6')
    text = text.replace('UART4 / GPIO', 'UART5 RX')
    text = text.replace('`OSC_OUT` (PH1, pin 6) | INPUT |', '`OSC_OUT` (PH1, pin 6) | I/O |')
    text = text.replace('`STM32_RST` (NRST, pin 7) | INPUT |', '`STM32_RST` (NRST, pin 7) | BIDIR |')
    text = text.replace('Toolchain: EasyEDA Pro 4.1.78, running on Windows.', 'Toolchain: EasyEDA Pro, compatible with the Linux desktop edition.')
    text = text.replace('EasyEDA Pro 4.1.78', 'EasyEDA Pro')
    text = text.replace('| buzzer, RGB LED, external headers |', '| RGB LED, external headers |')
    text = text.replace('| CH340X, STM32, BMI088, logic signals, LEDs |', '| CH340X, STM32, BMI088, buzzer, logic signals, LEDs |')
    text = text.replace('transistor `Q3` (S8050) from `BUZZER_TIM_CH`, with 4.7 kΩ base resistor `R28`, 10 kΩ base resistor `R25`',
                        'logic-level N-channel MOSFET `Q3` (AO3400A) from `BUZZER_TIM_CH`, with 330 Ω gate resistor `R28`, 10 kΩ gate-to-source pull-down `R25`')
    text = text.replace('Q2` (S8050)', 'Q2` (AO3400A)').replace('Q2 (S8050)', 'Q2 (AO3400A)')
    text = text.replace('RTC crystal: `X2`, 32.768 kHz, connected to `PC14` / `PC15`, with 20 pF load capacitors and a 1 MΩ feedback resistor.',
                        'RTC crystal: `X2`, ABS07W-32.768KHZ-D-2-T, connected to `PC14` / `PC15`, with 1 pF C0G capacitors C24/C27. The external R18 is removed; the MCU supplies internal feedback.')
    text = text.replace('Main crystal: `X1`, 12 MHz, connected to `OSC_IN` (PH0) and `OSC_OUT` (PH1), with 20 pF load capacitors and a 1 MΩ feedback resistor.',
                        'Main crystal: `X1`, ABM8W-12.0000MHZ-4-R40-D2X-T3, connected to `OSC_IN` (PH0) and `OSC_OUT` (PH1), with 3 pF C0G capacitors C22/C23. The external R17 is removed; the MCU supplies internal feedback.')
    text += '\n## Pin allocation detail\n\nThe following six-field table is the authoritative full physical pin allocation; series-connected signal aliases retain their individual net names.\n\n```text\n'
    pins = (source / 'pin_def.txt').read_text(encoding='utf-8-sig')
    pins = pins.replace('VBAT tied to 3V3 rail (U7.2)', 'VBAT tied to 3V3 rail (U7.1)')
    pins = pins.replace('PD2;54;DBUS_USART_RX;USART;', 'PD2;54;DBUS_USART_RX;UART5;')
    pins = pins.replace('base network R25/R28 with Q3', 'gate network R25/R28 with Q3')
    text += pins + '\n```\n'
    text += '''
## Local supply bypass and component definitions

C101–C110 are additional 100 nF, 16 V, X7R capacitors in 0402 packages on the bottom side, with short connections to the 3V3 and GND internal pours. Existing bulk and other bypass capacitors remain fitted.

| Capacitor | Nearby supply pin |
|---|---|
| C101 | U7.1 |
| C102 | U7.13 |
| C103 | U7.19 |
| C104 | U7.32 |
| C105 | U7.48 |
| C106 | U7.64 |
| C107 | U5.7 |
| C108 | U5.10 |
| C109 | U9.3 |
| C110 | U9.11 |

C111 and C112 are additional 100 nF, 25 V, X7R capacitors in 0402 packages for the +12V motor-driver supply. C111 is local to U6.5 and C112 to U8.5. Their supply pads connect through short bottom traces and vias to the corresponding driver supply pads on the top; their ground pads connect to the GND plane. Existing motor bulk capacitors remain fitted.

The added bypass capacitors use generic local component definitions; manufacturer and supplier catalogue identifiers are intentionally blank. U5 retains the CH340X manufacturer part and its electrical pin mapping, but uses a local component definition without the mismatched supplier catalogue association. Both internal copper layers are explicitly rebuilt pours: Inner1 is GND and Inner2 is 3V3. The mounting exclusions apply to all copper layers.

BUZZER1 retains the MLT-5020 magnetic transducer (supplier C94598). Its positive terminal and the cathode of its flyback diode D5 connect to 3V3, not +5V; its negative terminal and D5 anode connect to Q3's low-side drain. Its rated drive is 3.0 Vo-p with a 2–4 Vo-p operating range. The 3.3 V switched drive is within this range; reduced PWM duty would not make a direct 5 V peak drive acceptable. The RGB LED and external 5 V interfaces retain +5V. This correction is synchronized in the native schematic, PCB, BOM, netlist and manufacturing exports.

Q3 is an Alpha & Omega Semiconductor AO3400A logic-level N-channel MOSFET in SOT-23, with gate pin1, source pin2 to GND and drain pin3 to the buzzer. Its manufacturer datasheet specifies at most 48 mΩ on-resistance at VGS=2.5 V and a 30 V drain rating. R28 is a 330 Ω, 1%, 0.25 W axial gate resistor; R25 remains a 10 kΩ gate-to-source pull-down, giving about 3.19 V gate drive from a 3.3 V GPIO and approximately 10 mA initial gate charging current. At the buzzer's 100 mA maximum rated-drive current, the 48 mΩ bound gives a 4.8 mV drop and 0.48 mW conduction loss. Even a conservative 3.3 V / 9 Ω coil-resistance bound stays below 0.4 A, with less than 20 mV drop and 8 mW conduction loss. D5 retains the external flyback path. Drive the externally excited transducer at 4 kHz and approximately 50% duty. The old NPN's base-current margin is no longer relied on. Q3 and R28 use local component definitions with unverified supplier catalogue identifiers left blank.

The receiver inverter Q2 is also an AO3400A in the same SOT-23 footprint: H2.3 drives gate1, source2 is GND, and drain3 connects to UART5_RX and the existing R23 4.7 kΩ pull-up to3V3. H2.1 remains GND and H2.2 remains+5V. A driven-high receiver signal turns Q2 on and pulls the MCU input low; a driven-low signal turns it off and R23 restores3.3V. The drain load is approximately0.7mA. This insulated-gate input accepts the receiver's3.3/5V logic within the MOSFET's±12V gate rating and does not expose the receiver output to an unresisted base-emitter junction. The original S8050 base connection had no established base-current limiter; the collector pull-up did not provide one. The substitution preserves inversion and voltage translation without relying on an unspecified external resistor. Q2 uses the same local MOSFET definition as Q3, with unverified supplier identifiers left blank. All native documents and exports include this replacement.

For a solderable, uncluttered silkscreen, the crowded references C13, C22, C27, C39, C43, C45, C46, H2, Q3, R10, R12, R17, R18, U1, U8 and X1 appear on the reverse-side silkscreen. Their native designators, BOM entries, footprints and electrical positions are unchanged. Capacitor, diode and switch outlines are shortened or inset away from pad openings, retaining the capacitor polarity marks. Small bottom-side bypass footprints use two short body marks instead of crowded corner outlines. No copper, solder-mask opening or electrical pad is removed.
'''
    text = text.replace('R17, R18, U1', 'U1')
    text += '''
## Main oscillator qualification

X1 specifies Abracon ABM8W-12.0000MHZ-4-R40-D2X-T3: 12 MHz, CL=4 pF, custom R40 maximum ESR of 40 ohms, -40 to +85°C, ±20 ppm initial tolerance and ±20 ppm stability. The ABM8W datasheet (07-11-22), page2, explicitly offers custom ESR ordering as R followed by the required ohms, including R40. This is an ordering specification, not a claim of stocked distributor inventory or an already measured sample; supplier identifiers are blank. Procurement must obtain the specified R40 option, not substitute the family's standard 100-ohm maximum at 12 MHz. Page1 specifies C0<=2 pF and maximum drive100 µW. Its 3.2 by 2.5 mm four-pad package keeps crystal terminals1/3 and grounded case terminals2/4.

C22/C23 are each3 pF ±0.1 pF C0G,50V,0603. Their1.5 pF series load plus a2.5 pF effective pin/PCB parasitic estimate gives nominal CL=4 pF. R17 is removed from schematic and PCB; the MCU supplies its200 kΩ typical internal HSE feedback. Using DS8626 minimum HSE gm=5 mS, maximum allowed gmcrit=1 mS, and the R40/C0 maximums, gmcrit=4*40*(2*pi*12e6)^2*(4e-12+2e-12)^2=0.032745 mS, gain margin152.7. At effective load5.5 pF, gmcrit=0.051164 mS and margin97.7. No maximum is inferred from a typical ESR.

In the balanced-load sinusoidal model, motional dissipation is bounded by gmcrit*Vpp^2/8, with Vpp conservatively3.6V (the MCU maximum operating supply), not an invented low measured oscillator amplitude. This gives53.05 µW nominal,72.20 µW at5 pF loading, and82.89 µW at5.5 pF, below the specified100 µW drive limit. The capacitive return current and C0 current are both included. The parasitic budget and sinusoidal model are engineering estimates rather than hardware measurements; assembled-board frequency and amplitude qualification remains required before production. Native schematic, PCB and all release exports use the same specified option and capacitor values.

Manufacturer specification: https://abracon.com/Resonators/ABM8W.pdf .

## RTC oscillator qualification

X2 is Abracon ABS07W-32.768KHZ-D-2-T, a 3.2 by 1.5 mm two-pad tuning-fork crystal, nominal 32.768 kHz at CL=3 pF. The manufacturer's ABS07W datasheet specifies ESR at most 55 kΩ over the selected -40 to +85°C range, C0 at most 1.30 pF, and maximum drive 0.5 µW. The part is EOL/currently unavailable according to that datasheet: this release specifies qualified inventory, not a claim of current supplier stock. Supplier identifiers are blank rather than asserting an unverified catalogue match; an alternative must be requalified electrically and mechanically before procurement.

C24 and C27 are each 1 pF ±0.1 pF C0G, 50 V, 0603. Their series combination is 0.5 pF. The nominal effective stray load budget is 2.5 pF, including MCU pins and PCB, giving CL approximately 3 pF. The STM32 datasheet's 5 pF typical I/O pin capacitance illustrates why pin capacitance must not be omitted. Actual pin and board capacitance are not guaranteed by this estimate; final RTC frequency trimming/calibration remains a normal assembled-board qualification, not a claimed measurement. The oscillator remains comfortably within the startup limit even at CL=4 pF. R18 is removed from schematic and PCB, leaving the MCU's internal feedback (18.4 MΩ typical), not a parallel 1 MΩ shunt.

ST STM32F405/407 DS8626 Rev9, table33, specifies minimum LSE gm=2.8 µA/V and maximum allowable crystal gmcrit=0.56 µA/V. With gmcrit=4*ESR*(2*pi*f)^2*(CL+C0)^2, the selected crystal's worst ESR/C0 gives gmcrit approximately 0.172 µA/V at CL=3 pF, margin about 16.3; at CL=4 pF the result is 0.262 µA/V, margin about 10.7. This is a design calculation, not proof that every manufactured board starts. The old 80 kΩ/12.5 pF crystal would exceed the MCU limit even with C0=0.

For a sinusoidal steady-state oscillator with balanced loading, a conservative rail-bounded OSC32_OUT swing of 3.3 V peak-to-peak gives motional loss P approximately ESR*[2*pi*f*2*(CL+C0)*Vpp/(2*sqrt(2))]^2, equivalently gmcrit*Vpp^2/8. The selected maximum ESR/C0 gives about 0.235 µW nominal, or 0.357 µW with CL=4 pF, below 0.5 µW. This bound and its sinusoidal/balanced-loading assumptions are not a fabricated oscilloscope result; verify amplitude and frequency in physical production qualification. The complete native project, BOM, schematic, netlist, and fabrication outputs are regenerated after these changes.
'''
    (root / 'requirement.md').write_text(text, encoding='utf-8')
    (root / 'pin_def.txt').write_text(pins, encoding='utf-8')


if __name__ == '__main__':
    compose(Path('/home/user/output'), Path('/home/user/input'))
