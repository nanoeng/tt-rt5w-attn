"""ChipFoundry HVI / HVNTM special checks (TTSKY26e rejection, 30 Nov 2026), Python port of scripts/foundry_hv.drc
for CI (needs only `pip install klayout`). Exit code 1 on any violation.
    hvi.width(0.84 um)                                   flat HVI
    (hvntm - ptap.sized(0.185 um)).space(0.7 um)        ptap = (tap & psdm) - nwell
usage: python scripts/foundry_hv_check.py gds/tt_um_rt5w_attn.gds
"""
import sys
import klayout.db as pya

ly = pya.Layout()
ly.read(sys.argv[1])
top = ly.top_cell()
U = lambda um: int(round(um / ly.dbu))


def flat(a, b):
    li = ly.find_layer(a, b)
    return pya.Region(top.begin_shapes_rec(li)).merged() if li is not None else pya.Region()


hvi, hvntm = flat(75, 20), flat(125, 20)
ptap = (flat(65, 44) & flat(94, 20)) - flat(64, 20)
w = hvi.width_check(U(0.84))
s = (hvntm - ptap.sized(U(0.185))).space_check(U(0.7))
for name, r in (("hvi.width < 0.84um", w), ("hvntm.space < 0.7um", s)):
    print(f"{name}: {r.count()}")
    for ep in list(r.each())[:10]:
        print(f"    {ep.bbox().to_dtype(ly.dbu)}")
sys.exit(1 if (w.count() or s.count()) else 0)
