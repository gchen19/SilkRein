import sys
from PIL import Image
Image.MAX_IMAGE_PIXELS=None
# args: png x0 y0 x1 y1 (sheet mm) out
im=Image.open(sys.argv[1]); W,H=im.size
sx=W/420.0; sy=H/297.0
x0,y0,x1,y1=[float(v) for v in sys.argv[2:6]]
im.crop((int(x0*sx),int(y0*sy),int(x1*sx),int(y1*sy))).save(sys.argv[6])
