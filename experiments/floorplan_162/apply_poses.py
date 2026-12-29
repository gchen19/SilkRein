"""Run with KiCad's own python: strip the copper of BOARD, set poses, pour ground, save OUT.

    python3 -I apply_poses.py BOARD POSES.json OUT GROUND_NET

Every arm goes through here, the human placement too, so all arms route from the same start:
no track, no via, no pour but one ground zone per layer it belongs on.
"""

import json
import sys

import pcbnew

src, poses, out, ground = sys.argv[1:5]
b = pcbnew.LoadBoard(src)
for t in list(b.GetTracks()):
    b.Delete(t)
for z in list(b.Zones()):
    if not z.GetIsRuleArea():
        b.Delete(z)
with open(poses) as fh:
    poses = json.load(fh)
for f in b.GetFootprints():
    p = poses.get(f.GetReference())
    if p:
        f.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(p[0]), pcbnew.FromMM(p[1])))
        f.SetOrientationDegrees(p[2])
net = b.FindNet(ground)
if net:
    box = b.GetBoardEdgesBoundingBox()
    x0, y0, x1, y1 = box.GetLeft(), box.GetTop(), box.GetRight(), box.GetBottom()
    layers = [pcbnew.F_Cu, pcbnew.B_Cu] + ([pcbnew.In1_Cu] if b.GetCopperLayerCount() > 2 else [])
    for ly in layers:
        z = pcbnew.ZONE(b)
        z.SetLayer(ly)
        z.SetNet(net)
        z.SetLocalClearance(pcbnew.FromMM(0.2))
        z.SetMinThickness(pcbnew.FromMM(0.2))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        o = z.Outline()
        o.NewOutline()
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
            o.Append(x, y)
        b.Add(z)
pcbnew.SaveBoard(out, b)
