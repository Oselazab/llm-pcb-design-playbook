# Board-wide placement rules (no per-part rule overrides these)

1. One domain per part. Only listed barrier parts may straddle a barrier; nothing else in a barrier band.
2. One unbroken GND plane; at most one analog-ground island, joined once at a named tie under the converter's digital edge.
3. No signal crosses a domain it does not belong to; analog lines never run under the MCU or high-speed parts.
4. High-speed nets (RMII/QSPI/USB/differential) run straight over unbroken plane; place so no island or slot cuts under them.
5. Heat sources on one side, air/temperature sensors on the other, at least 25 mm apart.
6. Electrolytics at least 10 mm from hot bodies.
7. A plate/chassis temperature sensor within 5 mm of a hole that bolts to the plate.
8. Real bodies, not just pads: module overhangs and heights are drawn; nothing taller than the standoff under a module.
9. Optical windows: nothing taller than 5 mm within 10 mm of the emitter/receiver; tall parts at least 20 mm away.
10. Service access with the lid off: debug headers, buttons, LEDs, test points reachable and never under a module or next to mains.
11. Manufacturing: small passives at 0/90 degrees; pin-1 visible; assembly sides as approved.
12. Courtyards never touch; each fine-pitch IC keeps a 1 mm escape front; a via site beside each decoupler's GND pad.
