import sys, subprocess, json
def board(layers_tok, yoff, track_layer="In2.Cu"):
    return f'''(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")
 (general (thickness 1.6) (legacy_teardrops no))
 (paper "A4")
 (layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal)
  (1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user))
 (setup (pad_to_mask_clearance 0))
 (net 0 "") (net 1 "A") (net 2 "GND") (net 3 "P")
 (footprint "t:J" (layer "F.Cu") (at 100 100 0)
  (property "Reference" "J1" (at 0 -3 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
  (pad "1" thru_hole rect (at 0 0) (size 0.85 0.85) (drill 0.5) (layers "{layers_tok}" "*.Mask") (remove_unused_layers no) (net 1 "A"))
  (pad "2" thru_hole circle (at 0 -1) (size 0.85 0.85) (drill 0.5) (layers "{layers_tok}" "*.Mask") (remove_unused_layers no) (net 2 "GND")))
 (segment (start 97 {100+yoff}) (end 103 {100+yoff}) (width 0.2) (layer "{track_layer}") (net 3))
 (gr_rect (start 95 95) (end 105 105) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts"))
)
'''
rows=[]
for tok in ("F&B.Cu","*.Cu"):
    for yoff in (0.0, 0.40, 0.60):
        fn=f"b_{tok.replace('&','and').replace('*','all')}_{yoff}.kicad_pcb"
        open(fn,"w").write(board(tok,yoff))
        subprocess.run(["kicad-cli","pcb","drc","--format","json","--severity-all","-o",fn+".json",fn],capture_output=True)
        try:
            d=json.load(open(fn+".json"))
            kinds=sorted(v["type"] for v in d.get("violations",[]) if any("P" in (it.get("description","")) or "Track" in it.get("description","") for it in v.get("items",[])))
        except Exception as e: kinds=[f"ERR {e}"]
        print(f"{tok:7} yoff={yoff:.2f}  {kinds}")
