"""Copy the renders that were eyeballed into the repo's render convention dirs and into ./renders (committed)."""
import shutil, os
from kicad_mcp.render_dir import category_render_dir
from kicad_mcp.tools import authoring
here = os.path.dirname(os.path.abspath(__file__))
s = category_render_dir("schematic", "arm-e-r5-rs485_node"); p = category_render_dir("pcb", "arm-e-r5-rs485_node")
pairs = [("E_opus/_eval/sch_p1.png", s, "E_opus_sch.png"), ("BASE_default/_eval/sch_p1.png", s, "BASE_default_sch.png"),
         ("E_opus/scratch/zf_j3.png", s, "E_opus_zoom_J3_gnd_glyph_in_mirrored_connector.png"),
         ("E_opus/scratch/zf_j4.png", s, "E_opus_zoom_J4_added_global_label_over_wires.png"),
         ("E_opus/scratch/zf_vcc.png", s, "E_opus_zoom_AVCC_label_over_value.png"),
         ("E_opus/scratch/v8/z_pwr.png", s, "E_opus_zoom_power_row.png"),
         ("E_opus/scratch/v2s/sch.png", s, "E_opus_iter_v2s_frame_swallows_MCU.png"),
         ("E_opus/scratch/v1/sch.png", s, "E_opus_iter_v1_first_build.png"),
         ("E_opus/probes/p1/sch.png", s, "probe_p1_place_follows_chain.png"),
         ("E_opus/_eval/pcb.png", p, "E_opus_pcb.png"), ("E_opus/_eval/pcb_F_Cu.png", p, "E_opus_pcb_F_Cu.png"),
         ("E_opus/_eval/pcb_B_Cu.png", p, "E_opus_pcb_B_Cu.png"), ("E_opus/scratch/pcb_unrouted.png", p, "E_opus_pcb_unrouted.png")]
for src, d, name in pairs:
    shutil.copy(os.path.join(here, src), d / name); shutil.copy(os.path.join(here, src), os.path.join(here, "renders", name))
print(s); print(p)
