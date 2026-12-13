import sys
from PIL import Image
Image.MAX_IMAGE_PIXELS=None
src, out, x0,y0,x1,y1 = sys.argv[1], sys.argv[2], *map(float, sys.argv[3:7])
im = Image.open(src); W,H = im.size
im.crop((int(x0*W),int(y0*H),int(x1*W),int(y1*H))).save(out)
print(im.size)
