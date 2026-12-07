#!/mnt/c/ai_tools/vision_probe/venv/bin/python
"""First-frame grid (argv: out.jpg label...) or multi-frame strips with --strip."""
import subprocess, sys, tempfile
from PIL import Image, ImageDraw
W = "/mnt/c/ai_projects/workstation_ops/h3_3b"
strip = "--strip" in sys.argv
args = [a for a in sys.argv[1:] if a != "--strip"]
out, labels = args[0], args[1:]
def frame(label, frac, tmp):
    p = f"{W}/videos/{label}.mp4"
    d = float(subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",p],capture_output=True,text=True).stdout)
    f = f"{tmp}/{label}_{int(frac*100)}.png"
    subprocess.run(["ffmpeg","-v","error","-ss",f"{max(frac*d-0.05,0):.2f}","-i",p,"-frames:v","1",f],check=True)
    im = Image.open(f).convert("RGB"); return im.resize((368, round(im.height*368/im.width)))
with tempfile.TemporaryDirectory() as tmp:
    fracs = [0, .15, .35, .6, .8, 1.0] if strip else [0]
    cells = [(l, frame(l, f, tmp)) for l in labels for f in fracs]
cols = len(fracs) if strip else 4
h = cells[0][1].height + 16
sheet = Image.new("RGB", (368*cols, h*((len(cells)+cols-1)//cols)), "white")
for i,(l,im) in enumerate(cells):
    x,y = (i%cols)*368, (i//cols)*h
    sheet.paste(im,(x,y+16)); ImageDraw.Draw(sheet).text((x+3,y+2), l, fill="black")
sheet.save(f"{W}/sheets/{out}", quality=88)
