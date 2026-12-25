# Board review checklist

Run all of it before every fab release. Give each line PASS, FAIL or N/A and the file that proves it. "Looks fine" is not evidence. Replace values in angle brackets with your own from `requirements.yaml`, `safety_rules.yaml` and the datasheets.

## 1. Requirements
- [ ] 1.1 Nothing the client ruled out is on the schematic, board or BOM (radios, connectors, materials).
- [ ] 1.2 Every required interface, sensor and memory size is present, with the exact approved part number and suffix.
- [ ] 1.3 External accessories fit the electrical and mechanical interface.
- [ ] 1.4 Documents say what the board is certified to, and what it is not.

## 2. Automatic gates
- [ ] 2.1 ERC: 0 errors; each remaining warning explained in writing.
- [ ] 2.2 Netlist: no `?` references, no duplicates, no named net with a single pin.
- [ ] 2.3 DRC with zones refilled and schematic parity: 0 errors, 0 unconnected, 0 parity items (`router/drc_gate.py run`).
- [ ] 2.4 No dangling tracks or vias, no hole-to-hole warnings.
- [ ] 2.5 Every custom rule fires on a planted fault; the rule areas it names exist; reports kept.
- [ ] 2.6 `pcbgate gates`: every gate PASS.

## 3. Safety and isolation
- [ ] 3.1 Flood-fill the netlist from each domain, stopping only at the listed barrier parts: no net is in two domains and none is unassigned.
- [ ] 3.2 Clearance and creepage per domain pair meet <safety_rules.yaml> on every layer, slots and bare metal included.
- [ ] 3.3 Barrier parts have the rating the design counts on (reinforced or basic), with the certificate or datasheet page.
- [ ] 3.4 Fuse, surge part and supply are in the right order; fuse voltage and breaking capacity suit the supply.
- [ ] 3.5 Mounting holes, standoffs and screws keep the distance as metal bodies, not as holes.
- [ ] 3.6 Hazard text, barrier line and the area for the fab's marking are on the silkscreen and clear.

## 4. Circuit against datasheets
- [ ] 4.1 Every pin of every fitted IC, transformer and connector: number, name and net against the datasheet's pin table.
- [ ] 4.2 Polarity of diodes, TVS, LEDs and electrolytics on the schematic and on the pads.
- [ ] 4.3 Power budget at the highest temperature, inrush, hold-up, capacitive load limit of the supply, regulator divider values, inductor saturation.
- [ ] 4.4 Capacitor voltage and DC-bias derating; resistor power and working voltage.
- [ ] 4.5 Reset thresholds and timing, power sequencing, no back-powering of switched-off sections.
- [ ] 4.6 Crystal load capacitors from the crystal's own CL plus stray capacitance.
- [ ] 4.7 Analog range, filter corners, reference decoupling, one tie between grounds.
- [ ] 4.8 Strapping resistors against the strap table, with the MCU pin state during reset.
- [ ] 4.9 Bus addresses, one set of pull-ups per bus, chip selects pulled, terminations, level shifter enables.

## 5. Firmware and use
- [ ] 5.1 A path to power, flash and debug the board on a bench without its normal supply.
- [ ] 5.2 Pins that matter at boot are listed with their safe defaults.
- [ ] 5.3 Start-up order rules for shared buses are written down for firmware.
- [ ] 5.4 Inputs left open by DNP parts are listed; each rail and fault line has a test point.
- [ ] 5.5 The pin map is regenerated from the board's pads and matches the firmware header.

## 6. Placement and mechanics
- [ ] 6.1 `pcbgate` placement gate passes; accepted misses are signed.
- [ ] 6.2 Real 3D bodies checked for overlap, cable access and enclosure height on both sides.
- [ ] 6.3 Heat sources sit away from temperature-sensitive parts.
- [ ] 6.4 Drill sizes fit the largest lead plus margin; hand-fitted parts checked on a 1:1 print.
- [ ] 6.5 No placeholder footprint is left (`footprints` gate on the release board).

## 7. Routing
- [ ] 7.1 Fast signals run over an unbroken plane; `route_audit.py` split crossings are each explained.
- [ ] 7.2 Length, skew, pairing and impedance of each fast bus against its limit.
- [ ] 7.3 Power widths against current and allowed temperature rise; necks only inside IC courtyards.
- [ ] 7.4 `route_audit.py`: no hairlines, no odd via sizes, no open vias in solder pads, no acute corners.
- [ ] 7.5 Filled via-in-pad is used only on the parts it was ordered for.

## 8. Fab package
- [ ] 8.1 All copper, mask, paste and silk layers, outline with slots, separate plated and unplated drills.
- [ ] 8.2 `fab_release.py check` passes: BOM and CPL name the same parts, one reference per item, no DNP part.
- [ ] 8.3 `fab_release.py diff` against the last release: every change explained.
- [ ] 8.4 Fiducials on each assembled side, clear of the edge and of barriers.
- [ ] 8.5 Order form matches the board: layers, stackup, thickness, finish, via filling, marking, assembly sides.
- [ ] 8.6 Rotation of every polarised part checked in the fab's viewer.
- [ ] 8.7 The revision text on the board, the file names and the order agree.
