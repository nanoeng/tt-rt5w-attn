"""Foundry (ChipFoundry) HVI / HVNTM checks for TTSKY26e, 30 Nov 2026.

Foundry deck (reproduced exactly by scripts/foundry_hv.drc):
    hvi   = input(75, 20); hvntm = input(125, 20)
    ptap  = (input(65, 44) & input(94, 20)) - input(64, 20)
    hvi.width(0.84.um)                                  # HVI width >= 0.84 um (flat; corner-only contact = 0 um)
    (hvntm - ptap.sized(0.185.um)).space(0.7.um)        # HVNTM space >= 0.7 um after cutting p-taps + 0.185 um
Rejected revision: 299 HVI width, 90 HVNTM space (lsbank 212/87, hvif 76/3, readout 11/-).

Causes:
  * HVI: scripts/hvi_from_magic.py (21 Nov, for magic 8.3.568 hvi.5) replaced each cell's HVI by magic's
    regenerated HVI, which has 0.66-0.81 um pieces and corner-only contacts. The drawn HVI (PDK hvl cells, our
    macros) had 0 width errors, but the drawn HVI inside cells gives 818-876 hvi.5 errors in magic 8.3.568.
  * HVNTM: the top-level HVNTM gap closing of design/layout/merge.py was drawn over the p-tap rails of the
    hvl standard-cell rows (31 p-taps inside HVNTM; the 0.185 um cut leaves 0.54 um holes).

Fix (flat shapes in the top cell only; only layers 75/20 and 125/20 change):
  HVI   : cells keep magic's HVI (hvi.5 clean); the top cell gets drawn HVI minus current HVI, i.e. the union is
          drawn HVI + magic's additions. No HVI is added outside the drawn HVI, so none over low-voltage devices.
          Magic 8.3.568 with mask hints: 0 errors (hints in one cell, merged).
  HVNTM : the top-level HVNTM fill is removed within 0.185 um of every p-tap, and any remaining top-level fill
          piece still involved in an HVNTM space / width error (< 0.7 um) is dropped.
usage: python scripts/foundry_marker_fix.py in.gds drawn.gds out.gds
       (in = after hvi_from_magic.py; drawn = the merged GDS before the HVI replacement)
"""
import sys
import klayout.db as pya

src, drawn, out = sys.argv[1:4]
ly = pya.Layout()
ly.read(src)
top = ly.top_cell()
U = lambda um: int(round(um / ly.dbu))
lr = pya.Layout()
lr.read(drawn)


def flat(layout, cell, a, b):
    li = layout.find_layer(a, b)
    return pya.Region(cell.begin_shapes_rec(li)).merged() if li is not None else pya.Region()


HVI, HVNTM = (75, 20), (125, 20)

# ---------------------------------------------------------------- HVI
hvi_cur = flat(ly, top, *HVI)
hvi_drawn = flat(lr, lr.top_cell(), *HVI)
add = (hvi_drawn - hvi_cur).merged()
top.shapes(ly.layer(*HVI)).insert(add)
hvi_new = flat(ly, top, *HVI)
print(f"HVI: top-level +{add.count()} polygons ({add.area() * ly.dbu ** 2:.0f} um2); "
      f"outside drawn HVI: {(hvi_new - hvi_drawn).area() * ly.dbu ** 2:.1f} um2 (magic additions); "
      f"width errors {hvi_cur.width_check(U(0.84)).count()} -> {hvi_new.width_check(U(0.84)).count()}")

# ---------------------------------------------------------------- HVNTM
tap, psdm, nwell = flat(ly, top, 65, 44), flat(ly, top, 94, 20), flat(ly, top, 64, 20)
cut = ((tap & psdm) - nwell).sized(U(0.185))
li = ly.layer(*HVNTM)
it = top.begin_shapes_rec(li)
it.min_depth = 1
cell_hvntm = pya.Region(it).merged()                    # HVNTM drawn inside cells
top_hvntm = pya.Region(top.shapes(li)).merged()         # merge.py top-level closing fill
fill = top_hvntm - cut
for _ in range(10):
    test = (cell_hvntm + fill).merged() - cut
    bad = test.space_check(U(0.7)).polygons() + test.width_check(U(0.7)).polygons()
    rm = fill.interacting(bad.sized(U(0.01)))
    if rm.is_empty():
        break
    fill = fill - rm
top.shapes(li).clear()
top.shapes(li).insert(fill.merged())
test = flat(ly, top, *HVNTM) - cut
print(f"HVNTM: top-level fill {top_hvntm.count()} -> {fill.merged().count()} polygons; "
      f"space errors {test.space_check(U(0.7)).count()}, width errors {test.width_check(U(0.7)).count()}")
ly.write(out)
