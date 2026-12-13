import json,sys,os
sys.path.insert(0,'/home/user/SilkRoute/kicad_mcp')
from kicad_mcp.tools import authoring
D=os.path.dirname(os.path.abspath(__file__))
SHEETS={
 'mcu':"U1 U2 Y1 SW1 SW2 D1 D2 R1 R6 R7 R8 R9 R10 C1 C2 C5 C6 C7 C8 C9 C10 C11 C12 C13 C14 C15 C16 C17 J2 J3 J4".split(),
 'usb':"J1 U4 R2 R3 R4 R5".split(),
 'power':"J5 U5 D3 L1 C20 C21 C22 C23 C24 C25 R20 R21 R22 U3 C3 C4".split(),
 'analog':"U6 U7 J6 C40 C41 R50 R51 R52 D4 D5 D6 D7".split()+[f'R{i}' for i in range(30,46)]+[f'C{i}' for i in range(30,38)],
}
def load(name='daq_node.spec.json'):
    return json.load(open(os.path.join(D,name)))
