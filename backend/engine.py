"""Privacy-first, non-generative passport photo processing and physical-size exports."""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from math import ceil, floor
from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
from threading import RLock, Timer
from time import monotonic
from typing import Literal
from functools import lru_cache, wraps
import logging
import os

from PIL import Image, ImageEnhance, ImageFilter, ImageOps, UnidentifiedImageError
from docx import Document
from docx.shared import Inches, Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.section import WD_ORIENT
from reportlab.pdfgen import canvas

# Output resolution. 600 DPI keeps fine hair/skin detail; physical sizes are unchanged.
DPI = int(os.environ.get('PASSPORT_DPI', '600'))
PAPER_W, PAPER_H = 6*DPI, 4*DPI  # landscape 6 x 4 in
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_IMAGE_PIXELS = 30_000_000
# Photos are processed at most this many pixels on the long side. The largest
# print (Canada, 1654 px tall) still gets more source pixels than it needs, and
# memory use stays within a small server (a 12 MP phone photo shrinks to ~5 MP).
WORK_MAX_SIDE = int(os.environ.get('PASSPORT_MAX_SIDE', '2600'))
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

@dataclass(frozen=True)
class Preset:
    name: str
    width_mm: float
    height_mm: float
    note: str
    # Composition, as fractions of photo height (top = 0):
    head_fraction: float = .62        # target chin-to-crown height
    headroom: float = .10             # target gap above the crown
    head_range: tuple[float, float] = (.56, .68)
    eye_range: tuple[float, float] | None = None  # eye line, measured from the bottom

PRESETS = {
    # ICAO 9303 / Schengen: chin-to-crown 32-36 mm of 45 mm.
    "35x45": Preset("35 × 45 mm", 35, 45, "ICAO/Schengen layout: head 32–36 mm; verify country rules",
                    .755, .075, (.711, .80), (.47, .70)),
    # US State Dept: head 1–1 3/8 in, eyes 1 1/8–1 3/8 in from the bottom.
    "us-2x2": Preset("US 2 × 2 in", 50.8, 50.8, "US State Department: head 25–35 mm, eyes 28–35 mm from bottom",
                     .60, .08, (.50, .69), (.56, .69)),
    "1x1": Preset("1 × 1 in", 25.4, 25.4, "Generic square ID photo", .60, .08, (.50, .69), (.56, .69)),
    "40x60": Preset("40 × 60 mm", 40, 60, "Generic format: head ≈ 32–36 mm; verify country rules",
                    .57, .10, (.53, .61)),
    # HM Passport Office: head 29–34 mm of 45 mm; plain light grey or cream background.
    "uk": Preset("UK 35 × 45 mm", 35, 45, "UK passport: head 29–34 mm; plain light grey or cream background",
                 .70, .08, (.644, .756), (.47, .70)),
    # IRCC: 50 × 70 mm, chin to crown 31–36 mm; plain white or light background.
    "canada": Preset("Canada 50 × 70 mm", 50, 70, "Canadian passport: head 31–36 mm; plain white or light background",
                     .48, .09, (.443, .514)),
    # Indian passport: 2 × 2 in (51 mm), head 25–35 mm; plain white background.
    "india": Preset("India 2 × 2 in", 50.8, 50.8, "Indian passport: head 25–35 mm; plain white background",
                    .60, .08, (.50, .69), (.56, .69)),
    # China (MPS): 33 × 48 mm, head 28–33 mm, crown 3–5 mm below the top; white background.
    "china": Preset("China 33 × 48 mm", 33, 48, "Chinese passport/visa: head 28–33 mm, 3–5 mm above head; white background",
                    .64, .08, (.583, .688)),
}


# Balanced studio framing (default): official head size at the low end, leaving the most shoulders,
# within ICAO/Schengen limits. 'strict' uses the numeric rules above.
BALANCED = {
    "35x45": (.72, .08, (.711, .80), (.47, .70)),   # head ≈ 32.4 mm (ICAO 32–36)
    "us-2x2": (.58, .10, (.50, .69), (.56, .69)),
    "1x1": (.58, .10, (.50, .69), (.56, .69)),
    "40x60": (.55, .10, (.533, .61), None),        # head ≈ 33 mm (32–36)
    "uk": (.67, .09, (.644, .756), (.47, .70)),     # head ≈ 30 mm (29–34)
    "canada": (.46, .10, (.443, .514), None),       # head ≈ 32 mm (31–36)
    "india": (.58, .10, (.50, .69), (.56, .69)),
    "china": (.61, .08, (.583, .688), None),        # head ≈ 29 mm (28–33)
}


def _styled_preset(key: str, style: str = 'balanced') -> Preset:
    preset=PRESETS[key]
    if style!='balanced':return preset
    head,room,hr,er=BALANCED[key]
    return Preset(preset.name,preset.width_mm,preset.height_mm,preset.note,head,room,hr,er)


_STYLE=__import__('threading').local()


def _preset_for_size(size: tuple[int, int]) -> Preset:
    # Several presets share pixel sizes (UK/35x45, India/US); prefer the one being rendered.
    key=getattr(_STYLE,'key',None)
    if key in PRESETS and photo_pixels(PRESETS[key])==tuple(size):
        return _styled_preset(key,getattr(_STYLE,'value','strict'))
    for key,preset in PRESETS.items():
        if photo_pixels(preset)==tuple(size):
            return _styled_preset(key,getattr(_STYLE,'value','strict'))
    ratio=size[0]/size[1]
    square=.95<=ratio<=1.05
    return Preset('custom',0,0,'',.60 if square else .70,.10 if square else .08)

# Haar box geometry: eyes sit ~38% down the box, chin ~110%.
EYE_IN_FACE=.38
CHIN_IN_FACE=1.1

def photo_pixels(preset: Preset) -> tuple[int, int]:
    return round(preset.width_mm / 25.4 * DPI), round(preset.height_mm / 25.4 * DPI)


def load_photo(raw: bytes, full_size: bool = False) -> Image.Image:
    if not raw or len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("Upload a photo smaller than 15 MB")
    try:
        im = Image.open(BytesIO(raw))
        if im.format not in {"JPEG", "PNG", "WEBP"}:
            raise ValueError("Only JPG, PNG, and WebP photos are supported")
        if im.width*im.height>MAX_IMAGE_PIXELS:
            raise ValueError("Image exceeds the 30 megapixel processing limit")
        im.load()
        im = ImageOps.exif_transpose(im).convert("RGB")
        if max(im.size) > WORK_MAX_SIDE and not full_size:
            im.thumbnail((WORK_MAX_SIDE, WORK_MAX_SIDE), Image.Resampling.LANCZOS)
        return im
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid or oversized image") from exc


def _face_box(image: Image.Image, *, diagnostics: dict | None = None) -> tuple[float, float, float, float] | None:
    """Haar detection is a framing hint, never used to modify facial pixels."""
    try:
        import cv2
        import numpy as np
        small = image.copy()
        small.thumbnail((900, 900))
        rgb = np.asarray(small)
        gray = cv2.equalizeHist(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        faces = cascade.detectMultiScale(gray, scaleFactor=1.05, minNeighbors=4, minSize=(30, 30))
        # Haar can return duplicate boxes or tiny face-like clothing patterns.
        # Merge overlapping proposals; retain uncertain small regions as warnings.
        proposals=sorted((tuple(map(int,box)) for box in faces),key=lambda box:box[2]*box[3],reverse=True)
        faces=[]
        possible=0
        for candidate in proposals:
            x,y,w,h=candidate
            duplicate=False
            for px,py,pw,ph in faces:
                overlap=max(0,min(x+w,px+pw)-max(x,px))*max(0,min(y+h,py+ph)-max(y,py))
                if overlap/max(1,w*h+pw*ph-overlap)>.35:
                    duplicate=True
                    break
            if duplicate:continue
            if faces and w*h<faces[0][2]*faces[0][3]*.15:
                normalized=(x/small.width,y/small.height,w/small.width,h/small.height)
                if _eye_line_angle(small,normalized) is None:
                    possible+=1
                    continue
            faces.append(candidate)
        if diagnostics is not None:
            diagnostics['face_count']=len(faces)
            diagnostics['possible_extra_faces']=possible
            diagnostics['face_detection_available']=True
        if len(faces)==0:
            return None
        x, y, w, h = max(faces, key=lambda box: box[2] * box[3])
        return float(x / small.width), float(y / small.height), float(w / small.width), float(h / small.height)
    except Exception:
        if diagnostics is not None:
            diagnostics["face_detection_available"] = False
            diagnostics["face_count"] = 0
            diagnostics["possible_extra_faces"] = 0
        return None


LANDMARK_MODEL=os.path.join(os.path.dirname(os.path.abspath(__file__)),'models','face_landmarker.task')


@lru_cache(maxsize=1)
def _landmarker():
    from mediapipe.tasks.python import vision, BaseOptions
    return vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=LANDMARK_MODEL),
        output_facial_transformation_matrixes=True,num_faces=3,
        min_face_detection_confidence=.5))


_LANDMARK_LOCK=RLock()


def _head_angles(matrix):
    """Head pitch and yaw in degrees (positive pitch: chin lowered)."""
    import numpy as np
    from math import atan2, asin, degrees
    R=np.array(matrix)[:3,:3]
    return degrees(atan2(R[2,1],R[2,2])),degrees(asin(float(np.clip(-R[2,0],-1,1))))


def _centred_head_angles(rgb, face):
    """Head pitch and yaw measured with the face in the middle of the picture.

    The model assumes the camera points at the picture's centre, so the same face
    reads several degrees differently near the top or bottom of a photo.
    """
    import cv2
    import numpy as np
    import mediapipe as mp
    low,high=face.min(axis=0),face.max(axis=0)
    centre=(low+high)/2;scale=256/max(1.,float((high-low).max()))
    crop=cv2.warpAffine(rgb,np.float32([[scale,0,256-centre[0]*scale],[0,scale,256-centre[1]*scale]]),(512,512),
                        flags=cv2.INTER_AREA if scale<1 else cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    with _LANDMARK_LOCK:
        result=_landmarker().detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=crop))
    if not result.face_landmarks or not result.facial_transformation_matrixes:return None
    offsets=[abs(np.mean([p.x for p in f])-.5)+abs(np.mean([p.y for p in f])-.5) for f in result.face_landmarks]
    return _head_angles(result.facial_transformation_matrixes[int(np.argmin(offsets))])


def _landmark_geometry(image: Image.Image) -> dict | None:
    """Measured facial geometry (pixels) from 478 landmarks; None if unavailable.

    Used only to measure and frame. Facial pixels are never moved individually.
    """
    try:
        import numpy as np
        import mediapipe as mp
        from math import atan2, degrees
        sample=image.convert('RGB');sample.thumbnail((1280,1280))
        sx,sy=image.width/sample.width,image.height/sample.height
        with _LANDMARK_LOCK:
            result=_landmarker().detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=np.ascontiguousarray(np.asarray(sample))))
    except Exception:
        # The backup detector takes over, but skin cleanup and levelling are lost.
        logging.getLogger('uvicorn.error').exception('Face landmark model failed')
        return None
    if not result.face_landmarks:return {'count':0}
    faces=[np.array([(p.x*sample.width*sx,p.y*sample.height*sy) for p in f]) for f in result.face_landmarks]
    areas=[np.ptp(f[:,0])*np.ptp(f[:,1]) for f in faces]
    i=int(np.argmax(areas));pts=faces[i]
    count=sum(1 for a in areas if a>areas[i]*.15)
    eye_r=pts[[33,133,159,145]].mean(axis=0)   # subject's right eye (image left)
    eye_l=pts[[362,263,386,374]].mean(axis=0)
    left_eye,right_eye=sorted((eye_r,eye_l),key=lambda p:p[0])
    roll=degrees(atan2(right_eye[1]-left_eye[1],right_eye[0]-left_eye[0]))
    yaw=pitch=None
    if result.facial_transformation_matrixes:
        pitch,yaw=(_centred_head_angles(np.ascontiguousarray(np.asarray(sample)),pts/(sx,sy))
                   or _head_angles(result.facial_transformation_matrixes[i]))
    eye_mid=(left_eye+right_eye)/2
    chin=pts[152];top=pts[10]
    span=(float(pts[[234,93,132]][:,0].min()),float(pts[[454,323,361]][:,0].max()))
    h=max(1.,(chin[1]-eye_mid[1])/(CHIN_IN_FACE-EYE_IN_FACE))
    W,H=image.size
    face=((eye_mid[0]-h/2)/W,(eye_mid[1]-EYE_IN_FACE*h)/H,h/W,h/H)
    return {'count':count,'face':tuple(map(float,face)),'roll':float(roll),'yaw':yaw,'pitch':pitch,
            'eye_mid':tuple(map(float,eye_mid)),'chin':tuple(map(float,chin)),'forehead':tuple(map(float,top)),
            'span':span,'points':pts}


def _rotate_upright(image: Image.Image, angle: float, centre) -> Image.Image:
    """Rigid rotation of the whole photo about the eye midpoint (no facial warping)."""
    import cv2
    import numpy as np
    M=cv2.getRotationMatrix2D((float(centre[0]),float(centre[1])),float(angle),1.0)
    out=cv2.warpAffine(np.asarray(image.convert('RGB')),M,image.size,flags=cv2.INTER_CUBIC,borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(out)


def _estimate_eye_line_angle(image: Image.Image, face) -> float | None:
    """Only trust a plausible pair of eyes within the detected face."""
    import cv2
    import numpy as np
    from math import atan2, degrees
    fx, fy, fw, fh = face
    x, y, w, h = (round(fx*image.width), round(fy*image.height),
                  round(fw*image.width), round(fh*image.height))
    roi = image.crop((x,y,x+w,y+h))
    gray = cv2.equalizeHist(cv2.cvtColor(np.asarray(roi),cv2.COLOR_RGB2GRAY))
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_eye_tree_eyeglasses.xml')
    eyes = cascade.detectMultiScale(gray,scaleFactor=1.05,minNeighbors=4,minSize=(max(8,w//10),max(8,h//10)))
    candidates=[]
    for i, first in enumerate(eyes):
        for second in eyes[i+1:]:
            left,right=sorted((first,second),key=lambda eye:eye[0])
            lx,ly,lw,lh=map(float,left);rx,ry,rw,rh=map(float,right)
            dx=(rx+rw/2)-(lx+lw/2);dy=(ry+rh/2)-(ly+lh/2)
            if not (.25*w<dx<.7*w and lx+lw/2<.5*w<rx+rw/2):continue
            if not (.12*h<ly+lh/2<.6*h and .12*h<ry+rh/2<.6*h):continue
            angle=degrees(atan2(dy,dx))
            if abs(angle)>15 or min(lw,rw)/max(lw,rw)<.6:continue
            candidates.append((abs(lw-rw)+abs((ly+lh/2+ry+rh/2)/2-.35*h),angle))
    return min(candidates)[1] if candidates else None


def _eye_line_angle(image: Image.Image, face) -> float | None:
    try:
        return _estimate_eye_line_angle(image,face)
    except Exception:
        # An unavailable or failed detector is uncertainty, not evidence of a pose.
        return None


def _profile_pose_detected(image: Image.Image) -> bool:
    try:
        import cv2
        import numpy as np
        sample=image.copy();sample.thumbnail((700,700))
        gray=cv2.equalizeHist(cv2.cvtColor(np.asarray(sample),cv2.COLOR_RGB2GRAY))
        cascade=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_profileface.xml')
        return any(len(cascade.detectMultiScale(view,scaleFactor=1.1,minNeighbors=5,minSize=(40,40)))>0
                   for view in (gray,cv2.flip(gray,1)))
    except Exception:
        return False


def _straighten_portrait(image: Image.Image, face):
    """Rigid rotation only; discard rotation borders instead of filling them."""
    from math import sin, cos, radians
    angle=_eye_line_angle(image,face)
    # Eye-box centres vary with natural asymmetry and detector noise. Small
    # estimates are not evidence of camera roll: retain the original orientation.
    if angle is None or abs(angle)<3.0:return image,face
    theta=radians(angle);c,s=cos(theta),sin(theta)
    rotated=image.rotate(float(angle),resample=Image.Resampling.BICUBIC,expand=True)
    factor=min(image.width/(image.width*abs(c)+image.height*abs(s)),
               image.height/(image.width*abs(s)+image.height*abs(c)))
    # Leave a pixel of safety against interpolation touching the rotated border.
    cw,ch=max(1,int(image.width*factor)-2),max(1,int(image.height*factor)-2)
    left,top=(rotated.width-cw)//2,(rotated.height-ch)//2
    fx,fy,fw,fh=map(float,face)
    def transform(x,y):
        dx,dy=x-image.width/2,y-image.height/2
        return c*dx+s*dy+rotated.width/2-left,-s*dx+c*dy+rotated.height/2-top
    corners=[transform(x,y) for x in (fx*image.width,(fx+fw)*image.width)
             for y in (fy*image.height,(fy+fh)*image.height)]
    x1,y1=min(x for x,y in corners),min(y for x,y in corners)
    x2,y2=max(x for x,y in corners),max(y for x,y in corners)
    # Skip unsafe corrections that would cut the estimated hair/ear region.
    if x1-.25*(x2-x1)<0 or x2+.25*(x2-x1)>cw or y1-.6*(y2-y1)<0 or y2+.15*(y2-y1)>ch:
        return image,face
    return rotated.crop((left,top,left+cw,top+ch)),(x1/cw,y1/ch,(x2-x1)/cw,(y2-y1)/ch)


from functools import lru_cache

import os
# Portrait-quality models first; the tiny u2netp model is only a last resort.
SEGMENTATION_MODELS=tuple(m.strip() for m in os.environ.get(
    'PASSPORT_SEG_MODELS','isnet-general-use,u2net_human_seg,u2netp').split(',') if m.strip())


@lru_cache(maxsize=4)
def _background_session(model: str = 'u2netp'):
    import onnxruntime as ort
    from rembg import new_session
    # ONNX Runtime's memory pool keeps a large block reserved after each run;
    # without it the cut-out peaks about 260 MB lower.
    options=ort.SessionOptions()
    options.enable_cpu_mem_arena=False
    options.enable_mem_pattern=False
    return new_session(model,sess_opts=options)


def _refine_alpha(image: Image.Image, alpha: Image.Image, hair_limit: float | None = None) -> Image.Image:
    """Clean a model mask: drop detached blobs, fill holes, refine the edge band."""
    import cv2
    import numpy as np
    a=np.asarray(alpha,dtype=np.float32)/255.
    solid=(a>.5).astype('uint8')
    count,labels,stats,_=cv2.connectedComponentsWithStats(solid,connectivity=8)
    if count>2:
        largest=1+int(np.argmax(stats[1:,cv2.CC_STAT_AREA]))
        keep=np.zeros(count,bool);keep[largest]=True
        # Keep sizeable parts (e.g. a shoulder split by hair); drop specks.
        keep[1:]|=stats[1:,cv2.CC_STAT_AREA]>stats[largest,cv2.CC_STAT_AREA]*.04
        stray=~keep[labels]&(labels>0)
        a[cv2.dilate(stray.astype('uint8'),np.ones((5,5),np.uint8))>0]*=0
    # Fill enclosed holes inside the subject (e.g. light shirt patterns).
    filled=(a>.5).astype('uint8')*255
    flood=filled.copy();h,w=flood.shape
    mask=np.zeros((h+2,w+2),np.uint8)
    for seed in ((0,0),(w-1,0)):
        if flood[seed[1],seed[0]]==0:cv2.floodFill(flood,mask,seed,128)
    holes=flood==0
    a[holes]=1.
    return Image.fromarray(np.clip(_key_hair_edge(image,a,hair_limit)*255,0,255).round().astype('uint8'),'L')


# Curl strands at the hair outline (see _edge_strands): line width relative to
# image size, opacity mapping (start, range) of strand strength relative to the
# hair/backdrop contrast, opacity cap, and how far past the outline they reach.
STRAND_SIGMA=.0005
STRAND_T=(.01,.06)
STRAND_MAX=.85
STRAND_REACH=.03


def _edge_strands(rgb, B, F, scale):
    """Curl strands at the outline: thin dark lines against the local backdrop.

    Out-of-focus outer curls key as faint fuzz, but each strand is still a dark
    line over the wall. Their line strength relative to the hair/backdrop
    contrast becomes their opacity, so the outline keeps the person's own wisps.
    """
    import cv2
    import numpy as np
    Lw=np.array([.299,.587,.114],dtype=np.float32)
    L=rgb@Lw
    contrast=(B@Lw)-(F@Lw)
    sigma=max(1.,scale*STRAND_SIGMA)
    g=cv2.GaussianBlur(L,(0,0),sigma)
    xx=cv2.Sobel(g,cv2.CV_32F,2,0,ksize=3);yy=cv2.Sobel(g,cv2.CV_32F,0,2,ksize=3)
    xy=cv2.Sobel(g,cv2.CV_32F,1,1,ksize=3)
    tr=xx+yy;d=np.sqrt((xx-yy)**2+4*xy*xy)
    l1,l2=(tr-d)/2,(tr+d)/2
    # Dark lines, not dark dots: across-strand curvature minus along-strand.
    line=(np.maximum(l2,0)-np.maximum(l1,0))*sigma*sigma/4
    rel=line/np.maximum(contrast,20.)
    t0,t1=STRAND_T
    return np.clip((rel-t0)/t1,0,STRAND_MAX)*(contrast>20)


def _key_hair_edge(image: Image.Image, a, hair_limit: float | None = None):
    """Per-strand edge alpha from colour, in a band around the model outline.

    Each band pixel's opacity is its position between the local backdrop colour
    and the local subject colour. Curls and gaps between them separate cleanly;
    where the two colours are too similar the model mask is kept.
    """
    import cv2
    import numpy as np
    H,W=a.shape;scale=max(H,W)
    ell=lambda r:cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,2*r+1))
    solid=(a>.5).astype(np.uint8)
    k_in=max(2,round(scale*.005));k_out=max(4,round(scale*.012))
    fg=cv2.erode(solid,ell(k_in));near=cv2.dilate(solid,ell(k_out))
    bg=(near==0).astype(np.float32)
    band=(near>0)&(fg==0)
    if not band.any() or bg.sum()<100 or fg.sum()<100:return a
    rgb=np.asarray(image.convert('RGB'),dtype=np.float32)
    # Local colour estimates at reduced size (they are smooth by construction).
    f=max(1,round(scale/600))
    small=(max(1,W//f),max(1,H//f))
    def local(mask,sigma):
        m=cv2.resize(mask.astype(np.float32),small,interpolation=cv2.INTER_AREA)
        c=cv2.resize(rgb,small,interpolation=cv2.INTER_AREA)
        num=cv2.GaussianBlur(c*m[...,None],(0,0),sigma/f);den=cv2.GaussianBlur(m,(0,0),sigma/f)
        col=num/np.maximum(den[...,None],1e-4)
        return cv2.resize(col,(W,H),interpolation=cv2.INTER_LINEAR),cv2.resize(den,(W,H),interpolation=cv2.INTER_LINEAR)
    bgm=bg.copy();fgm=fg.astype(np.float32)
    B,bden=local(bgm,scale*.02)
    F,fden=local(fgm,scale*.008)
    for sigma_b,sigma_f in ((scale*.008,scale*.005),(scale*.004,scale*.004)):
        d=F-B;n2=(d*d).sum(2)
        raw=((rgb-B)*d).sum(2)/np.maximum(n2,1.)
        # Pixels next to the hair that are clearly backdrop (or clearly hair) sharpen
        # the local colour estimates, so wall shading near the head is not keyed in.
        bgm=np.maximum(bg,(band&(raw<.12)).astype(np.float32))
        fgm=np.maximum(fg.astype(np.float32),(band&(raw>.9)&(a>.5)).astype(np.float32))
        B2,bden2=local(bgm,sigma_b)
        F2,fden2=local(fgm,sigma_f)
        # Where the finer estimate has few samples (e.g. mid-gap between curls),
        # keep the wider one instead of losing confidence.
        wb=np.clip(bden2/.1,0,1)[...,None];wf=np.clip(fden2/.1,0,1)[...,None]
        B=B2*wb+B*(1-wb);F=F2*wf+F*(1-wf)
    d=F-B;n2=(d*d).sum(2)
    key=((rgb-B)*d).sum(2)/np.maximum(n2,1.)
    inside=a>.5
    # Crisp transition: the camera's 10-15 px blur at a curl edge becomes a
    # narrow edge. Outside the model outline only clearly hair-coloured pixels
    # count, so faint backdrop shading never becomes a halo.
    key=np.where(inside,np.clip((key-.28)/.44,0,1),np.clip((key-.42)/.36,0,1))
    trust=np.clip((np.sqrt(n2)-30.)/40.,0,1)*np.clip(bden/.05,0,1)*np.clip(fden/.05,0,1)
    soft=cv2.GaussianBlur(a,(0,0),1.)
    out=a.copy()
    out[band]=(trust*key+(1-trust)*soft)[band]
    if hair_limit is not None:
        # Out-of-focus outer curls: the person's own strands, hair only (above the
        # eye line), never along the neck, shoulders or clothing.
        reach=(cv2.dilate(solid,ell(max(4,round(scale*STRAND_REACH))))>0)&(fg==0)
        rows=np.clip((hair_limit-np.arange(H,dtype=np.float32))/max(1.,scale*.02),0,1)[:,None]
        strands=_edge_strands(rgb,B,F,scale)*trust*rows
    out[fg>0]=1.;out[near==0]=0.
    if hair_limit is not None:
        out[reach]=np.maximum(out[reach],strands[reach])
    # Drop keyed specks and strand fragments that are not attached to the subject
    # (faint ones too, so no dust floats beside the hair).
    count,labels,stats,_=cv2.connectedComponentsWithStats((out>.04).astype(np.uint8),connectivity=8)
    if count>2:
        main=1+int(np.argmax(stats[1:,cv2.CC_STAT_AREA]))
        stray=(labels>0)&(labels!=main)&(stats[labels,cv2.CC_STAT_AREA]<(scale*.01)**2)
        out[stray]=0.
    return out


def _model_mask(image: Image.Image) -> Image.Image:
    """The cut-out model's own mask for this photo (its slowest step), cached."""
    key='mask'+sha256(image.tobytes()).hexdigest()+str(image.size)
    with _CACHE_LOCK:cached=_cache_get(_SEGMENT_CACHE,key)
    if cached is not None:return Image.open(BytesIO(cached[0])).convert('L')
    try:
        from rembg import remove
    except ImportError as exc:
        raise RuntimeError("Background processing is unavailable. Restart the service after installing backend requirements.") from exc
    rgba=None;last=None
    for model in SEGMENTATION_MODELS:
        try:
            rgba = remove(image.convert("RGBA"), session=_background_session(model), post_process_mask=True)
            break
        except Exception as exc:
            last=exc
    if rgba is None:
        raise RuntimeError("Background model could not load. Check the service internet connection for its first download and try again.") from last
    if not isinstance(rgba, Image.Image):
        raise RuntimeError("Background removal returned an invalid result")
    mask=rgba.convert("RGBA").getchannel('A')
    if mask.size==image.size:
        output=BytesIO();mask.save(output,format='PNG',compress_level=1)
        with _CACHE_LOCK:_cache_put(_SEGMENT_CACHE,key,output.getvalue(),{},SEGMENT_CACHE_ITEMS,SEGMENT_CACHE_BYTES)
    return mask


def _remove_background(image: Image.Image, hair_limit: float | None = None, tilt=None) -> Image.Image:
    """Cut the person out. `tilt` is (photo before levelling, angle, centre): the
    model then runs on that photo and its mask is turned, so levelled sizes and
    Original size share one model run. Edges are still refined on `image` itself."""
    if tilt is None:
        mask=_model_mask(image)
    else:
        source,angle,centre=tilt
        mask=_model_mask(source)
        if mask.size==source.size:mask=_rotate_upright(mask,angle,centre).convert('L')
    if mask.size!=image.size:
        raise RuntimeError("Background removal returned an invalid result")
    result=image.convert('RGBA')
    try:
        result.putalpha(_refine_alpha(image.convert('RGB'),mask,hair_limit))
    except Exception:
        result.putalpha(mask)
    return result


def _rgb(hexcode: str) -> tuple[int, int, int]:
    if len(hexcode) != 7 or not hexcode.startswith("#"):
        raise ValueError("Background color must be a #RRGGBB value")
    try:
        return tuple(bytes.fromhex(hexcode[1:]))
    except ValueError as exc:
        raise ValueError("Invalid background color") from exc


def _smart_crop_box(image: Image.Image, size: tuple[int, int], face, *,
                    zoom: float = 1, offset_x: float = 0, offset_y: float = 0,
                    head_top_hint: float | None = None, allow_top_pad: bool = False,
                    head_span: tuple[float, float] | None = None):
    """Aspect-correct crop that places the head per the preset's photo standard.

    With ``allow_top_pad`` (replacement backgrounds only) the window may extend above
    the source; that area is transparent and becomes plain background colour.
    """
    ratio = size[0] / size[1]
    spec = _preset_for_size(size)
    pad_limit = .22 if allow_top_pad else 0.
    max_h = min(image.height/(1-pad_limit), image.width / ratio)
    if face is not None:
        fx, fy, fw, fh = face
        x, y, w, h = fx*image.width, fy*image.height, fw*image.width, fh*image.height
        # Haar boxes exclude hair and ears. Protect an expanded head region.
        if head_span is not None:
            # Measured cheek-to-cheek width plus room for ears and hair.
            sl,sr=head_span[0]*image.width,head_span[1]*image.width
            pad=(sr-sl)*.14
            head_left, head_right = max(0, sl-pad), min(image.width, sr+pad)
        else:
            head_left, head_right = max(0, x-.25*w), min(image.width, x+1.25*w)
        head_top, chin = max(0, y-.6*h), min(image.height, y+CHIN_IN_FACE*h)
        if head_top_hint is not None:
            head_top = max(0, min(y, head_top_hint))
        head_h = chin-head_top
        min_h = max(head_h/.92, (head_right-head_left)/ratio)
        if min_h > max_h:
            raise ValueError("This photo is too tightly framed for the selected size. Upload a wider portrait showing the full head and shoulders, or choose another size.")
        crop_h = min(max_h, max(min_h, head_h/spec.head_fraction) / zoom)
        crop_h = max(min_h, crop_h)
        # When the photo ends below the shoulders, the window cannot move down to
        # give standard headroom; let the head fill a little more of the frame
        # (still within the preset's allowed range) instead of sitting too low.
        fit = (image.height-head_top)/max(.5,1-spec.headroom)
        if fit < crop_h and zoom == 1 and offset_y == 0:
            largest = (spec.head_fraction+spec.head_range[1])/2
            crop_h = max(fit, head_h/largest, min_h)
        crop_w = crop_h*ratio
        left = x+w/2-crop_w/2 + offset_x*crop_w*.3
        top = head_top-spec.headroom*crop_h + offset_y*crop_h*.3
        if spec.eye_range is not None and zoom == 1 and offset_y == 0:
            # Nudge the window so the eye line lands inside the preset's band,
            # keeping at least EYE_MIN_HEADROOM above the crown.
            eyes = y+EYE_IN_FACE*h
            lo, hi = spec.eye_range[0]+.01, spec.eye_range[1]-.01
            need_top = eyes-(1-lo)*crop_h          # eye_from_bottom grows with top
            max_top = eyes-(1-hi)*crop_h
            if top < need_top:
                top = min(need_top, head_top-EYE_MIN_HEADROOM*crop_h)
            elif top > max_top:
                top = max_top
        lowest_top = -pad_limit*crop_h
        # Move the window inside the source while keeping the protected head in it.
        left = max(max(0, head_right-crop_w), min(left, min(head_left, image.width-crop_w)))
        top = max(max(lowest_top, chin-crop_h), min(top, min(head_top, image.height-crop_h)))
    else:
        # A conservative upper-centred crop retains the top of a portrait.
        crop_h = min(image.height, image.width/ratio) / zoom
        crop_w = crop_h*ratio
        left = max(0, min((image.width-crop_w)/2 + offset_x*crop_w*.3, image.width-crop_w))
        top = max(0, min(offset_y*crop_h*.3, image.height-crop_h))
    crop_width, crop_height = round(crop_w), round(crop_h)
    left = max(0, min(round(left), image.width-crop_width))
    top = max(min(0, round(top)), min(round(top), image.height-crop_height))
    return (left, top, left+crop_width, top+crop_height)


def _framing_report(box, face, head_top: float | None, source_size, spec: Preset) -> dict:
    """Measure the produced composition against the preset's numeric standard."""
    fx,fy,fw,fh=face
    sw,sh=source_size
    crop_h=box[3]-box[1]
    crown=head_top if head_top is not None else (fy-.6*fh)*sh
    chin=(fy+CHIN_IN_FACE*fh)*sh
    eyes=(fy+EYE_IN_FACE*fh)*sh
    out={'head_ratio':round((chin-crown)/crop_h,3),
         'crown_margin':round((crown-box[1])/crop_h,3),
         'eye_from_bottom':round((box[3]-eyes)/crop_h,3),
         'head_mm':round((chin-crown)/crop_h*spec.height_mm,1) if spec.height_mm else None,
         'head_range':spec.head_range,'eye_range':spec.eye_range,
         'crown_measured':head_top is not None}
    out['head_ok']=spec.head_range[0]<=out['head_ratio']<=spec.head_range[1]
    out['eyes_ok']=spec.eye_range is None or spec.eye_range[0]<=out['eye_from_bottom']<=spec.eye_range[1]
    return out


def _pixel_head_top(image: Image.Image, face) -> float | None:
    """Locate a clear head/background transition without loading a segmentation model."""
    import cv2
    import numpy as np
    fx,fy,fw,fh=map(float,face)
    sample=image.copy();sample.thumbnail((900,900))
    width,height=sample.size
    y0=max(0,round((fy-.9*fh)*height));y1=min(height,round((fy+.1*fh)*height))
    left0,left1=max(0,round((fx-.65*fw)*width)),max(0,round((fx-.45*fw)*width))
    right0,right1=min(width,round((fx+1.45*fw)*width)),min(width,round((fx+1.65*fw)*width))
    middle0,middle1=max(0,round((fx-.2*fw)*width)),min(width,round((fx+1.2*fw)*width))
    if min(left1-left0,right1-right0)<max(3,fw*width*.04) or y1-y0<8:return None
    lab=cv2.cvtColor(np.asarray(sample),cv2.COLOR_RGB2LAB).astype(np.float32)
    left=np.median(lab[y0:y1,left0:left1],axis=1)
    right=np.median(lab[y0:y1,right0:right1],axis=1)
    if float(np.percentile(np.linalg.norm(left-right,axis=1),80))>30:return None
    background=(left+right)/2
    difference=np.linalg.norm(lab[y0:y1,middle0:middle1]-background[:,None,:],axis=2)
    occupied=(difference>24).mean(axis=1)>.18
    runs=np.convolve(occupied.astype(int),np.ones(4,dtype=int),mode='valid')
    starts=np.flatnonzero(runs==4)
    if len(starts)==0:return None
    first=int(starts[0])
    # An already occupied upper boundary or intermittent pattern is not a hairline.
    if first<3 or float(occupied[first:].mean())<.75:return None
    return max(0.,(y0+first-max(2,fh*height*.015))*image.height/height)


def _subject_head_top(foreground: Image.Image, face) -> float | None:
    """Locate visible hair above the face in a subject mask, instead of guessing headroom."""
    import numpy as np
    fx,fy,fw,fh=map(float,face)
    left=max(0,round((fx-.2*fw)*foreground.width))
    right=min(foreground.width,round((fx+1.2*fw)*foreground.width))
    bottom=min(foreground.height,round((fy+.3*fh)*foreground.height))
    if right<=left or bottom<3:return None
    alpha=np.asarray(foreground.getchannel('A'))[:bottom,left:right]
    occupied=(alpha>180).sum(axis=1)>=max(3,round((right-left)*.12))
    runs=np.convolve(occupied.astype(int),np.ones(3,dtype=int),mode='valid')
    rows=np.flatnonzero(runs==3)
    if len(rows)==0:return None
    top = float(max(0,int(rows[0])-2))
    # Reject leaked background and masks that do not plausibly include the hair.
    if not max(0,(fy-.75*fh)*foreground.height) <= top <= fy*foreground.height:
        return None
    return top


def _shoulder_slope(foreground: Image.Image, face) -> tuple[float | None, str]:
    """Compare paired torso-contour points, avoiding the head and neckline."""
    import numpy as np
    from math import atan, degrees
    fx,fy,fw,fh=map(float,face)
    width,height=foreground.size
    cx=(fx+fw/2)*width; w=fw*width; h=fh*height
    start=max(0,round(fy*height+.75*h))
    stop=min(height,round(fy*height+2.6*h))
    alpha=np.asarray(foreground.getchannel('A'))
    half=max(2,round(w*.015))
    def surface(column):
        if column-half<0 or column+half>=width or stop-start<5:return None
        occupied=(alpha[start:stop,column-half:column+half+1]>180).mean(axis=1)>.7
        runs=np.convolve(occupied.astype(int),np.ones(3,dtype=int),mode='valid')
        matches=np.flatnonzero(runs==3)
        if len(matches)==0:return None
        y=start+int(matches[0])
        depth=max(3,round(h*.15))
        if y+depth>=height:return None
        if (alpha[y:y+depth,column-half:column+half+1]>180).mean()<.8:return None
        # A contour already present at the search boundary is ambiguous (hair/clipping).
        return None if y<=start+2 else y
    slopes=[]
    for distance in (.67,.72,.78,.85,1.,1.15):
        left,right=round(cx-distance*w),round(cx+distance*w)
        ly,ry=surface(left),surface(right)
        if ly is not None and ry is not None:
            slopes.append((ry-ly)/(right-left))
    if len(slopes)<2:return None,'unavailable'
    slope=float(np.median(slopes))
    if float(np.max(np.abs(np.asarray(slopes)-slope)))>.07:return None,'unavailable'
    angle=degrees(atan(slope))
    if abs(angle)<2:return 0.,'level'
    if abs(angle)>15:return None,'unavailable'
    return float(np.clip(slope,-.1763,.1763)),'corrected'


def _collar_zone(shape, left: float, right: float, bottom: float):
    """Neck, collar and placket area under the face: never used as texture source."""
    import numpy as np
    z=np.zeros(shape,bool)
    z[:max(0,int(bottom)),max(0,int(left)):max(0,int(right))]=True
    return z


def _fabric_fill(rgb, known, hole, seed: int, src=None):
    """Fill `hole` with matching clothing, working only on the rows that hold clothing."""
    import numpy as np
    rows=np.nonzero((known|hole).any(1))[0]
    y0=max(0,int(rows[0])-16) if len(rows) else 0
    out=rgb.astype(np.float32)
    out[y0:]=_fabric_patch(out[y0:],known[y0:],hole[y0:],seed,None if src is None else src[y0:],min(hole.shape))
    return out


def _fabric_patch(rgb, known, hole, seed: int, src, extent: int):
    """Fill a narrow `hole` with clothing matching the `known` body around it.

    Colour comes from normalised blurs of the known fabric at growing radii, so
    it meets the real shirt without a seam; texture is real fabric taken from a
    2-D offset of the shirt (whole patches, not row-by-row copies, which streak).
    """
    import numpy as np, cv2
    H,W=hole.shape
    rgb=rgb.astype(np.float32); m=known.astype(np.float32)
    def gb(x,sig):
        if sig<=6: return cv2.GaussianBlur(x,(0,0),sig)
        f=sig/4; sw,sh=max(1,int(W/f)),max(1,int(H/f))
        y=cv2.GaussianBlur(cv2.resize(x,(sw,sh),interpolation=cv2.INTER_AREA),(0,0),4)
        return cv2.resize(y,(W,H),interpolation=cv2.INTER_LINEAR)
    def nblur(sig):
        w=gb(m,sig)
        return gb(rgb*m[...,None],sig)/np.maximum(w,1e-4)[...,None],w
    s=max(2.,extent*.012)     # scales follow the whole photo, not just these rows
    # Coarse to fine, each level blended in by how much known fabric it sees (no steps).
    mid=np.broadcast_to(rgb[known].mean(0) if known.any() else np.zeros(3,np.float32),rgb.shape).copy()
    for sig in (s*27,s*9,s*3,s):
        v,w=nblur(sig); c=np.clip(w/.3,0,1)[...,None]
        mid=mid*(1-c)+v*c
    low,_=nblur(s)
    detail=(rgb-low)
    rng=np.random.default_rng(seed)
    # Skip fabric with unusually strong structure (collar edges, seams, buttons,
    # shadows); even patterns such as knit stripes spread their energy evenly.
    e=gb(np.abs(detail).sum(2),s*4)
    known=known if src is None else src    # colour above uses all fabric; texture only `src`
    if known.sum()>50:
        known=known&(e<=np.percentile(e[known],70)*1.15)
    det=np.zeros_like(rgb); wsum=np.zeros(hole.shape,np.float32); left=hole.copy()
    ys,xs=np.nonzero(hole)
    r=max(8,int(extent*.25))
    # Take texture from fabric near the hole: a short horizontal reach keeps the
    # collar, placket and buttons in the middle of the shirt from being copied out.
    hw=int(xs.max()-xs.min())+1
    rx=max(8,min(r,hw+int(W*.12)))
    for it in range(8):
        if not left.any(): break
        best=None
        # Near-horizontal shifts first (vertical patterns stay lined up); wider
        # vertical reach only for what they cannot cover.
        ry0,ry1=(r//6,r//12) if it<5 else (r,r)
        kd,ld=known[::4,::4],left[::4,::4]    # candidates scored at 1/4 size (shifts in steps of 4)
        for _ in range(60):
            dy,dx=4*int(rng.integers(-ry0,ry1+1)//4),4*int(rng.integers(-rx,rx+1)//4)
            if abs(dx)<(xs.max()-xs.min())//2+2 and abs(dy)<(ys.max()-ys.min())//2+2: continue
            n=int((np.roll(kd,(dy//4,dx//4),(0,1))&ld).sum())*16
            if best is None or n>best[0]: best=(n,dy,dx)
        if not best or best[0]<max(20,left.sum()*.01):
            if it<5: continue
            break
        _,dy,dx=best
        cov=np.roll(known,(dy,dx),(0,1))&left
        if not cov.any(): continue
        # Feathered patch: soft weight that also reaches into neighbouring patches
        # wherever this source is valid, so patch borders blend instead of cutting.
        avail=(np.roll(known,(dy,dx),(0,1))&hole).astype(np.float32)
        w=gb(cov.astype(np.float32),s*2.5)*avail
        w=np.maximum(w,cov.astype(np.float32)*.5)
        det+=np.roll(detail,(dy,dx),(0,1))*w[...,None]; wsum+=w; left&=~cov
    det=det/np.maximum(wsum,1e-4)[...,None]
    out=rgb.copy(); out[hole]=(mid+det)[hole]
    return out


EYE_MIN_HEADROOM=.06  # floor when nudging the crop for the eye line
BODY_EXTEND_MAX=.6   # added rows, as a fraction of the source height
BODY_CHIN_GAP=.25    # copied band starts this many face heights below the chin


def _extend_body(image: Image.Image, foreground: Image.Image, face, head_top: float,
                 size: tuple[int, int]) -> tuple[Image.Image, Image.Image, int]:
    """Continue the clothing below a photo that ends too high for the preset.

    Only rows below the source are added: the copied band starts well under the
    chin, so the face, neck and hair are never duplicated. Texture is mirrored
    and softened with distance; the silhouette continues straight down.
    """
    import numpy as np, cv2
    spec=_preset_for_size(size)
    H,W=image.height,image.width
    fx,fy,fw,fh=face
    chin=(fy+CHIN_IN_FACE*fh)*H
    head_h=chin-head_top
    crop_h=head_h/spec.head_fraction
    need=int(np.ceil(head_top-spec.headroom*crop_h+crop_h-H+.04*crop_h))+2  # room for eye-line nudge
    band=int(H-(chin+BODY_CHIN_GAP*fh*H))
    need=min(need,int(H*BODY_EXTEND_MAX))
    if need<=2 or band<8:
        return image,foreground,0
    # The last source rows are often smeared (sensor edge, earlier warps): drop them.
    fg=np.asarray(foreground.convert('RGBA'),dtype=np.float32)
    lum=fg[...,:3].mean(2); body=fg[...,3]>=250
    dy=(np.abs(np.diff(lum,axis=0))*body[1:]).sum(1)/np.maximum(body[1:].sum(1),1)
    ref=float(np.median(dy[H-band:H-1])) if band>2 else 0.
    trim=3
    while trim<int(H*.25) and dy[H-1-trim]<ref*.4:
        trim+=1
    trim=min(trim+int(H*.01),band-8) if band>16 else trim
    fg=fg[:H-trim]
    base=np.asarray(image.convert('RGB'),dtype=np.float32)[:H-trim]
    H-=trim; band-=trim; need+=trim
    rgb,a=fg[...,:3],fg[...,3]
    f=max(2,min(16,band//4))  # overlap rows cross-faded into the extension
    idx=np.arange(need+f)
    # Two half-offset tilings of the band, weighted so each one's seam is hidden
    # by the other; low frequencies are pinned to the bottom row's colour.
    m=(a>=250).astype(np.float32)
    m=cv2.erode(m,np.ones((5,5),np.uint8))
    sg=max(2.,band*.15)
    wsum=cv2.GaussianBlur(m,(0,0),sg)
    lo=cv2.GaussianBlur(rgb*m[...,None],(0,0),sg)/np.maximum(wsum,1e-3)[...,None]
    inside=m[H-band:]>0
    mean=rgb[H-band:][inside].mean(0) if inside.any() else rgb[H-1].mean(0)
    trust=np.clip(wsum/.02,0,1)[...,None]   # fall back to the mean only far from any fabric
    lo=lo*trust+mean*(1-trust)
    # Only fine fabric grain is carried down: folds and shading (mid frequencies)
    # repeated row after row read as horizontal bands, most visibly on dark cloth.
    sf=max(1.5,H*.004)
    ws=cv2.GaussianBlur(m,(0,0),sf)
    mid=cv2.GaussianBlur(rgb*m[...,None],(0,0),sf)/np.maximum(ws,1e-3)[...,None]
    md=cv2.erode(m,np.ones((9,9),np.uint8))  # keep creases at the outline (arm seams) out
    detail=(rgb-mid)*md[...,None]
    sd=float(detail[H-band:][md[H-band:]>0].std()) if (md[H-band:]>0).any() else 1.
    detail=np.clip(detail,-2.5*sd,2.5*sd)          # isolated strong edges would streak
    # Irregular cross-faded blocks from the band, so nothing repeats on a fixed period.
    rng=np.random.default_rng(band*7919+W)
    bh=max(8,min(band,band//2+4)); step=max(2,bh//2)
    win=np.hanning(bh+2)[1:-1][:,None,None].astype(np.float32)
    acc=np.zeros((need+f+bh,W,3),np.float32); wacc=np.zeros((need+f+bh,1,1),np.float32)
    for y0 in range(-step,need+f,step):
        o=int(rng.integers(0,band-bh+1)); s0=max(0,y0)
        blk=detail[H-band+o:H-band+o+bh]
        blk=np.roll(blk,int(rng.integers(-bh,bh+1)),axis=1)*m[H-1][None,:,None]
        acc[s0:y0+bh]+=(blk*win)[s0-y0:]; wacc[s0:y0+bh]+=win[s0-y0:]
    tex=acc[:need+f]/np.maximum(wacc[:need+f],1e-3)
    tex=tex+lo[H-1][None]
    t=((np.arange(f)+1)/(f+1))[:,None,None]
    blend=rgb[H-f:H]*(1-t)+tex[:f]*t
    tex=tex[f:]; idx=idx[:need]
    fg[H-f:H,:,:3]=np.where(fg[H-f:H,:,3:]>=250,blend,fg[H-f:H,:,:3])
    # Outer body edges in the band, continued along their slope (shoulders widen
    # downward, never narrow), with no gaps between them.
    ys,Ls,Rs=[],[],[]
    for y in range(H-band,H):
        c=np.nonzero(a[y]>=128)[0]
        if len(c): ys.append(y); Ls.append(c[0]); Rs.append(c[-1])
    xs=np.arange(W)[None,:]
    yy=H+np.arange(need)
    if len(ys)>=4:
        ls=min(0.,np.polyfit(ys,Ls,1)[0]); rs=max(0.,np.polyfit(ys,Rs,1)[0])
        L=np.clip(Ls[-1]+ls*(yy-H+1),0,W-1)[:,None]; R=np.clip(Rs[-1]+rs*(yy-H+1),0,W-1)[:,None]
        new_a=np.clip(np.minimum(xs-L+.5,R-xs+.5)+.5,0,1)*255.
    else:
        new_a=np.repeat(a[H-1][None],need,0)
    ext=np.concatenate([tex,new_a[...,None]],2)
    fg2=Image.fromarray(np.clip(np.concatenate([fg,ext],0),0,255).astype(np.uint8),'RGBA')
    base[H-f:H]=np.where(fg[H-f:H,:,3:]>=250,blend,base[H-f:H])
    img2=Image.fromarray(np.clip(np.concatenate([base,tex],0),0,255).astype(np.uint8),'RGB')
    return img2,fg2,need-trim


def _fill_body_to_frame(image: Image.Image, foreground: Image.Image, box, row0: int, face=None):
    """Close background left between the clothing and the photo's side edges.

    Below the first row where the body touches a side of the crop, the clothing
    runs to that edge; gaps under the arm are filled by mirroring fabric from the
    same row across the body's outline. Rows above that (head, neck, the air
    above the shoulders) are untouched.
    """
    import numpy as np
    fg=np.asarray(foreground.convert('RGBA'),dtype=np.float32).copy()
    base=np.asarray(image.convert('RGB'),dtype=np.float32).copy()
    H,W=fg.shape[:2]
    x0,x1=max(0,int(box[0])),min(W,int(np.ceil(box[2])))
    y1=min(H,int(np.ceil(box[3]))); row0=max(0,int(row0))
    import cv2
    a=fg[...,3]; hm=np.zeros((H,W),bool)
    n=x1-x0
    for side in (0,1):
        cols=np.arange(x0,x1) if side==0 else np.arange(x1-1,x0-1,-1)
        # The body counts as reaching this side once it comes within a small
        # margin of it (sources often leave a sliver of wall beside the arm).
        m=max(1,int(n*.15))
        sub=a[row0:y1][:,cols]>=128
        if not sub[:,:m].any():
            continue
        # Shoulder line per column (first body row), continued outward with the
        # slope of the nearby shoulder so the filled clothing keeps a natural
        # sloping top instead of a flat step.
        band=max(m+4,int(n*.30))
        has=sub[:,:band].any(0)
        top=np.where(has,sub[:,:band].argmax(0),np.nan)+row0
        ok=~np.isnan(top)
        c=np.arange(band)
        if ok.sum()>=4:
            slope,icpt=np.polyfit(c[ok],top[ok],1)
            slope=float(np.clip(slope,-1.2,-.4))        # rises toward the neck
            ref=int(c[ok][0]); yref=float(top[ok][0])
            start=np.where(ok,top,yref+slope*(c-ref))
            start=np.minimum(start,yref+slope*(c-ref)) if ref>0 else start
        else:
            start=np.full(band,float(row0))
        for y in range(row0,y1):
            body=np.nonzero(a[y,cols]>=200)[0]
            if len(body) and 0<body[0]<=n*.35:
                g=np.arange(body[0]+2)
                g=g[(g>=band)|(y>=start[np.minimum(g,band-1)])]
                hm[y,cols[g]]=True
    changed=bool(hm.any())
    if changed:
        known=cv2.erode((a>=250).astype(np.uint8),np.ones((5,5),np.uint8))>0
        known[:row0]=False; known&=~hm
        src=known
        if face is not None:
            fx,fy,fw,fh=face
            src=known&~_collar_zone(known.shape,(fx-.2*fw)*W,(fx+1.2*fw)*W,(fy+(CHIN_IN_FACE+1.1)*fh)*H)
        rgb=_fabric_fill(fg[...,:3],known,hm,seed=int(hm.sum()),src=src)
        fg[...,:3]=np.where(hm[...,None],rgb,fg[...,:3]); base=np.where(hm[...,None],rgb,base); fg[...,3][hm]=255
    if not changed:
        return image,foreground
    return (Image.fromarray(np.clip(base,0,255).astype(np.uint8),'RGB'),
            Image.fromarray(np.clip(fg,0,255).astype(np.uint8),'RGBA'))


SIDE_EXTEND_MAX=.3    # added columns per side, as a fraction of the source width


def _extend_sides(image: Image.Image, foreground: Image.Image, face, head_top: float,
                  size: tuple[int, int]) -> tuple[Image.Image, Image.Image, int]:
    """Widen a source too narrow for the preset by continuing the clothing outward.

    Only columns outside the source are added. Rows where the edge column is
    background stay background, so the head and hair are never widened; rows
    where the shoulders reach the edge continue sideways with tiled shirt texture.
    """
    import numpy as np, cv2
    spec=_preset_for_size(size)
    H,W=image.height,image.width
    fx,fy,fw,fh=face
    chin=(fy+CHIN_IN_FACE*fh)*H
    crop_w=(chin-head_top)/spec.head_fraction*size[0]/size[1]
    side=min(int(np.ceil((crop_w-W)/2))+2,int(W*SIDE_EXTEND_MAX))
    if side<=2:
        return image,foreground,0
    fg=np.asarray(foreground.convert('RGBA'),dtype=np.float32)
    base=np.asarray(image.convert('RGB'),dtype=np.float32)
    row0=int(chin+BODY_CHIN_GAP*fh*H)

    collar_y=(fy+(CHIN_IN_FACE+1.1)*fh)*H
    def grow(fg,base,lr):
        # Extend to the left of column 0.
        a=fg[...,3]
        band=max(8,int(W*.15))
        # Shoulder line: top of the body in the edge band, extrapolated outward.
        cols=np.arange(band)
        body=a[row0:,:band]>=128
        has=body.any(0)
        ytop=np.where(has,row0+body.argmax(0),np.nan)
        ok=~np.isnan(ytop)
        if ok.sum()>=4 and ok[:6].all():         # the body must actually reach the edge
            slope,icpt=np.polyfit(cols[ok],ytop[ok],1)
            slope=float(np.clip(-slope,.4,1.2))   # rises toward the neck, falls outward
            y0=float(np.nanmedian(ytop[:6])) if ok[:6].any() else float(icpt)
            d=np.arange(side,0,-1)                 # distance outward for each new column
            edge=y0+slope*d
            rows=np.arange(H)[:,None]
            new_a=np.clip((rows-edge[None,:])/1.5+.5,0,1)*255.
        else:
            new_a=np.zeros((H,side),np.float32)
        full=np.concatenate([np.concatenate([np.zeros((H,side,3),np.float32),new_a[...,None]],2),fg],1)
        b=np.concatenate([np.zeros((H,side,3),np.float32),base],1)
        if not (new_a>0).any():
            return full,b
        k=max(3,int(W*.06))   # edge glow / matting halo at the old edge is re-synthesised too
        known=np.zeros(full.shape[:2],bool)
        known[row0:,side:]=cv2.erode((a[row0:]>=250).astype(np.uint8),np.ones((5,5),np.uint8))>0
        hole=np.zeros_like(known); hole[:,:side]=new_a>0; hole[:,side:side+k]=(a[:,:k]>=128)&hole[:,side-1:side]
        known&=~hole
        rgb=_fabric_fill(full[...,:3],known,hole,seed=band*104729+H,
                         src=known&~_collar_zone(known.shape,lr[0]+side,lr[1]+side,collar_y))
        full[...,:3]=np.where(hole[...,None],rgb,full[...,:3]); b=np.where(hole[...,None],rgb,b)
        return full,b

    L0,R0=(fx-.2*fw)*W,(fx+1.2*fw)*W
    fg,base=grow(fg,base,(L0,R0))
    f2,b2=grow(fg[:,::-1].copy(),base[:,::-1].copy(),(W-1-R0,W-1-L0))
    fg,base=np.ascontiguousarray(f2[:,::-1]),np.ascontiguousarray(b2[:,::-1])
    # Below the shoulder line the body is solid: close pockets of background
    # left between the source silhouette and the continued clothing.
    a=fg[row0:,:,3]
    filled=np.maximum.accumulate(a,axis=0)
    hole=(filled-a)>64
    if hole.any():
        fg[row0:,:,3]=filled
        hm=np.zeros(fg.shape[:2],bool); hm[row0:]=hole
        known=cv2.erode((fg[...,3]>=250).astype(np.uint8),np.ones((5,5),np.uint8))>0
        known[:row0]=False; known&=~hm
        rgb=_fabric_fill(fg[...,:3],known,hm,seed=int(hm.sum()))
        fg[...,:3]=np.where(hm[...,None],rgb,fg[...,:3]); base=np.where(hm[...,None],rgb,base)
    fg2=Image.fromarray(np.clip(fg,0,255).astype(np.uint8),'RGBA')
    img2=Image.fromarray(np.clip(base,0,255).astype(np.uint8),'RGB')
    return img2,fg2,side


def _level_shoulders(foreground: Image.Image, face) -> tuple[Image.Image, str]:
    """Move the torso only; preserve every head/face pixel and its orientation."""
    import cv2
    import numpy as np
    slope,status=_shoulder_slope(foreground,face)
    if slope is None or slope==0:return foreground,status
    width,height=foreground.size
    fx,fy,fw,fh=map(float,face)
    cx=(fx+fw/2)*width;y=fy*height;w=fw*width;h=fh*height
    yy,xx=np.indices((height,width),dtype=np.float32)
    # Freeze the complete upper head, ears, face and jaw; ease motion through the neck.
    upper=np.clip((y+.95*h-yy)/max(1.,.1*h),0,1)
    centre=np.clip((.64*w-np.abs(xx-cx))/max(1.,.09*w),0,1)
    jaw=np.clip((y+1.4*h-yy)/max(1.,.2*h),0,1)
    protected=np.maximum(upper,centre*jaw)
    displacement=slope*(xx-cx)*(1-protected)
    # Backward mapping with x unchanged keeps the protected face geometrically exact.
    map_y=(yy+displacement).astype(np.float32)
    rgba=np.asarray(foreground,dtype=np.float32)/255
    premultiplied=rgba.copy();premultiplied[:,:,:3]*=rgba[:,:,3:4]
    # Mirror at the bottom edge so a raised torso still reaches the frame (no empty
    # wedge) and fabric continues naturally instead of smearing into stripes.
    moved=cv2.remap(premultiplied,xx,map_y,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT_101)
    output=moved.copy()
    output[:,:,:3]/=np.maximum(output[:,:,3:4],1e-6)
    output=np.clip(output*255,0,255).round().astype('uint8')
    # Explicit copying guarantees bit-for-bit equality where the head is protected.
    output[protected>=1]=np.asarray(foreground)[protected>=1]
    result=Image.fromarray(output,'RGBA')
    # Verify the contour improved; discard an uncertain adjustment.
    new_slope,new_status=_shoulder_slope(result,face)
    if new_slope is None or abs(new_slope)>abs(slope)*.55:
        return foreground,'unavailable'
    return result,'corrected'


def _skin_retouch_mask(image: Image.Image, face):
    """Adaptive skin colour model with protected features; independent of skin tone."""
    import cv2
    import numpy as np
    from PIL import ImageDraw
    x,y,w,h=map(float,face)
    lab=cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2LAB).astype(np.float32)
    # Sample cheeks and forehead, avoiding eyes, mouth, nose highlights and hair.
    samples=Image.new('L',image.size,0)
    draw=ImageDraw.Draw(samples)
    for l,t,r,b in ((.18,-.02,.82,.17),(.12,.48,.34,.72),(.66,.48,.88,.72)):
        draw.rectangle((x+l*w,y+t*h,x+r*w,y+b*h),fill=255)
    values=lab[np.asarray(samples)>0]
    if len(values)<10:return np.zeros(lab.shape[:2],np.float32)
    centre=np.median(values[:,1:],axis=0)
    distances=np.linalg.norm(values[:,1:]-centre,axis=1)
    tolerance=max(12.,min(28.,float(np.percentile(distances,85))*1.8+4))
    distance=np.linalg.norm(lab[:,:,1:]-centre,axis=2)
    colour_weight=np.clip((tolerance-distance)/(tolerance*.45),0,1)
    skin_light=float(np.median(values[:,0]))
    light_weight=np.clip((lab[:,:,0]-max(8,skin_light*.4))/max(12,skin_light*.25),0,1)
    area=Image.new('L',image.size,0)
    draw=ImageDraw.Draw(area)
    draw.ellipse((x+.04*w,y-.16*h,x+.96*w,y+1.02*h),fill=255)
    # Keep eyes/brows, nose definition and lips out of cosmetic smoothing.
    draw.rectangle((x+.08*w,y+.19*h,x+.92*w,y+.47*h),fill=0)
    draw.ellipse((x+.36*w,y+.4*h,x+.64*w,y+.76*h),fill=0)
    draw.ellipse((x+.2*w,y+.74*h,x+.8*w,y+1.02*h),fill=0)
    geometry=np.asarray(area,dtype=np.float32)/255
    feather=cv2.GaussianBlur(geometry,(0,0),max(1.,w*.012))
    # Multiply the original geometry so feathering never leaks into protected features.
    return geometry*feather*colour_weight*light_weight


def _retouch_skin(image: Image.Image, face) -> Image.Image:
    """Gently reduce luminance noise without replacing skin chroma or marks."""
    if face is None:return image
    import cv2
    import numpy as np
    rgb=np.asarray(image)
    lab=cv2.cvtColor(rgb,cv2.COLOR_RGB2LAB).astype(np.float32)
    mask=_skin_retouch_mask(image,face)
    if float(mask.max())==0:return image
    w,h=float(face[2]),float(face[3])
    luma=lab[:,:,0]
    # Edge-preserving base cleanup leaves pores and natural fine texture visible.
    base=cv2.bilateralFilter(luma,7,16,max(2.,w*.012))
    clean_luma=luma+.45*(base-luma)
    # Separate fine texture from broader smudges. Only the low-frequency layer
    # is evened out; the original pores and fine detail are carried through.
    radius=max(3.,w*.055)
    average_mask=mask.copy()
    coverage=cv2.GaussianBlur(average_mask,(0,0),radius)
    def skin_average(channel):
        return cv2.GaussianBlur(channel*average_mask,(0,0),radius)/np.maximum(coverage,.001)
    low_frequency=cv2.GaussianBlur(luma,(0,0),max(1.,w*.005))
    local_tone=skin_average(low_frequency)
    tone_correction=np.clip((local_tone-low_frequency)*.5,-9,9)
    # Do not draw a replacement value from an area without nearby skin samples.
    clean_luma+=tone_correction*np.clip(coverage/.2,0,1)
    # Shine/glare: broad highlights well above the surrounding skin tone are pulled
    # back toward it. Only luminance changes, so skin colour is not replaced.
    broad=cv2.GaussianBlur(luma,(0,0),max(2.,w*.02))
    shine=np.clip((broad-local_tone-9.)/10.,0,1)
    clean_luma-=np.clip((broad-local_tone)*.6,0,18)*shine*np.clip(coverage/.2,0,1)
    # Strong local detail may be a mole, scar or other permanent mark. Exclude it,
    # rather than trying to infer whether it is a temporary blemish.
    neighbourhood=cv2.medianBlur(luma.astype('uint8'),5).astype(np.float32)
    marks=((np.abs(luma-neighbourhood)>7)|(luma<skin_average(luma)-8)).astype('uint8')
    marks=cv2.dilate(marks,np.ones((5,5),np.uint8))
    mask=mask*(1-marks)
    # Keep the skin average tied to the same immutable mask as its denominator.
    # A bounded chromaticity correction reduces small colour noise without the
    # grey Lab patches caused by changing the sampling mask mid-calculation.
    original=rgb.astype(np.float32)
    total=np.maximum(original.sum(axis=2),1.)
    chroma=original/total[:,:,None]
    corrected_chroma=chroma.copy()
    for channel in range(3):
        local=skin_average(chroma[:,:,channel])
        corrected_chroma[:,:,channel]+=np.clip((local-chroma[:,:,channel])*.4,-.006,.006)*np.clip(coverage/.2,0,1)
    corrected_chroma/=np.maximum(corrected_chroma.sum(axis=2,keepdims=True),.001)
    gain=np.clip((clean_luma+1)/(luma+1),.88,1.07)
    processed=corrected_chroma*total[:,:,None]*gain[:,:,None]
    result=rgb.astype(np.float32)+(processed-rgb)*mask[:,:,None]
    return Image.fromarray(np.clip(result,0,255).round().astype('uint8'))


def _conservative_finish(image: Image.Image, face, alpha: Image.Image | None = None) -> Image.Image:
    """Bounded luminance finish at output resolution; no resynthesis or skin blur."""
    import cv2
    import numpy as np
    from PIL import ImageDraw
    x,y,w,h=map(float,face)
    left,top,right,bottom=max(0,round(x)),max(0,round(y)),min(image.width,round(x+w)),min(image.height,round(y+h))
    if right<=left or bottom<=top:return image
    rgb=np.asarray(image,dtype=np.float32)
    luma=np.asarray(image.convert('L'),dtype=np.float32)
    sample=luma[top:bottom,left:right]
    median=float(np.median(sample))
    low,high=np.percentile(sample,(10,90))
    flatness=float(np.clip((55.-(high-low))/35.,0,1))
    mask=Image.new('L',image.size,0)
    ImageDraw.Draw(mask).ellipse((x-.10*w,y-.12*h,x+1.10*w,y+1.12*h),fill=255)
    face_weight=np.asarray(mask.filter(ImageFilter.GaussianBlur(float(max(2,w*.07)))),dtype=np.float32)/255.
    # Exposure is relative to the input, never to a light-skin brightness target.
    gamma=max(.88,1.-(155.-median)*.0015) if median<155 else 1.025 if median>215 else 1.
    # Flat captures need separation more than an indiscriminate brightness lift.
    flat_exposure=flatness*float(np.clip((median-75.)/30.,0,1))
    gamma=1.-(1.-gamma)*(1.-.65*flat_exposure)
    exposure=255*(luma/255.)**gamma
    exposure=luma*np.clip((exposure+1)/(luma+1),.96,1.28)
    # A monotone midtone curve supplies separation; local detail is bounded by
    # neighbouring tones so broad high-pass halos cannot appear on flat skin.
    kernel=np.ones((3,3),np.uint8)
    base=exposure+np.clip((luma-median)*(.18*flatness),-8.,8.)
    mid_detail=luma-cv2.GaussianBlur(luma,(0,0),max(2.,w*.035))
    tonal=np.clip(base+np.clip(mid_detail*.22,-5.,5.),cv2.erode(base,kernel),cv2.dilate(base,kernel))
    toned=luma+(tonal-luma)*face_weight
    # Sharpen real final-size detail. Limit overshoot to neighbouring values so
    # a cutout boundary cannot acquire a new bright/dark outline.
    detail=toned-cv2.GaussianBlur(toned,(0,0),.65)
    detail=np.sign(detail)*np.maximum(np.abs(detail)-.7,0)
    sharpened=toned+np.clip(detail*.70,-5.,5.)
    sharpened=np.clip(sharpened,cv2.erode(toned,kernel),cv2.dilate(toned,kernel))
    detail_delta=sharpened-toned
    if alpha is not None:
        opaque=(np.asarray(alpha)>=250).astype('uint8')
        # Keep the alpha contour and existing spill correction untouched.
        interior=cv2.erode(opaque,np.ones((5,5),np.uint8)).astype(np.float32)
        detail_weight=cv2.GaussianBlur(interior,(0,0),.6)*interior
        toned=luma+(tonal-luma)*face_weight*detail_weight
        sharpened=toned+detail_delta*detail_weight
    else:
        subject=Image.new('L',image.size,0)
        ImageDraw.Draw(subject).ellipse((x-.4*w,y-.65*h,x+1.4*w,y+2.6*h),fill=255)
        detail_weight=np.asarray(subject.filter(ImageFilter.GaussianBlur(float(max(2,w*.08)))),dtype=np.float32)/255.
        sharpened=toned+(sharpened-toned)*detail_weight
    gain=np.clip((sharpened+1)/(luma+1),.80,1.40)
    # A common RGB gain preserves chromaticity, bounds changes to 16 levels
    # per channel and avoids clipping highlights. No channel-wise whitewashing.
    peak=np.maximum(rgb.max(axis=2),1.)
    gain=np.clip(gain,1.-16./peak,1.+16./peak)
    gain=np.minimum(gain,255./peak)
    return Image.fromarray(np.clip(rgb*gain[:,:,None],0,255).round().astype('uint8'))


FACE_OVAL=[10,338,297,332,284,251,389,356,454,323,361,288,397,365,379,378,400,377,152,148,176,149,150,136,172,58,132,93,234,127,162,21,54,103,67,109]
_PROTECT=[[33,7,163,144,145,153,154,155,133,173,157,158,159,160,161,246],
          [362,382,381,380,374,373,390,249,263,466,388,387,386,385,384,398],
          [46,53,52,65,55,70,63,105,66,107],[276,283,282,295,285,300,293,334,296,336],
          [61,146,91,181,84,17,314,405,321,375,291,409,270,269,267,0,37,39,40,185]]
# Lower nose (tip, wings, nostrils): its highlights are 3-D form, not glare.
NOSE=[4,45,275,64,294,98,327,2,1,19,94,48,278,115,344,5,195]


# Share of glare removed. The rest stays as natural sheen, which carries the
# face's form (nose bridge, cheekbones); full removal reads as airbrushed.
GLARE_STRENGTH=.45

# Pose limits for a straight-on portrait (degrees; asymmetry is the wider/narrower
# nose-to-cheek width). Beyond these the photo is flagged for a retake.
TURN_MAX=4.
ASYM_MAX=1.15
# Level faces read about 0 to 8 degrees, depending on the person's features, so the
# lowered-chin limit sits higher than the raised-chin one.
CHIN_RAISED_MAX=6.
CHIN_LOWERED_MAX=12.


def _fast_blur(x, sigma: float):
    """Gaussian blur; wide ones run on a downscaled copy (same look, far faster)."""
    import cv2
    if sigma<=8:
        return cv2.GaussianBlur(x,(0,0),sigma)
    H,W=x.shape[:2]; f=sigma/4
    y=cv2.GaussianBlur(cv2.resize(x,(max(1,int(W/f)),max(1,int(H/f))),interpolation=cv2.INTER_AREA),(0,0),4)
    return cv2.resize(y,(W,H),interpolation=cv2.INTER_LINEAR)


def _studio_skin(image: Image.Image, pts, strength: float = 1.0) -> Image.Image:
    """Run the skin cleanup on the face region only; nothing outside it changes."""
    import numpy as np
    pts=np.asarray(pts,dtype=np.float32)
    oval=pts[FACE_OVAL]; pad=.25*float(np.ptp(oval[:,0]))
    x0,y0=(max(0,int(v)) for v in oval.min(0)-pad)
    x1,y1=(min(m,int(np.ceil(v))) for m,v in zip(image.size,oval.max(0)+pad))
    if x1-x0<8 or y1-y0<8:return image
    out=image.convert('RGB')
    out.paste(_skin_cleanup(out.crop((x0,y0,x1,y1)),pts-np.array([x0,y0],np.float32),strength),(x0,y0))
    return out


def _above_shoulders(step):
    """Hair steps change nothing below the chin, so they skip those rows."""
    @wraps(step)
    def run(image, alpha, pts, *strands):
        import numpy as np
        pts_=np.asarray(pts); oval=pts_[FACE_OVAL]
        bottom=int(np.ceil(oval[:,1].max()+.35*float(np.ptp(oval[:,0]))))
        if alpha is None or bottom<16 or bottom>=image.height*.95:
            return step(image,alpha,pts,*strands)
        area=(0,0,image.width,bottom)
        head=image.crop(area)
        part=step(head,alpha.crop(area),pts,*(None if v is None else v[:,:bottom] for v in strands))
        if part is head:return image
        out=image.copy();out.paste(part,(0,0))
        return out
    return run


def _skin_cleanup(image: Image.Image, pts, strength: float = 1.0) -> Image.Image:
    """Landmark-guided studio cleanup: removes shine/sweat glare and evens mottling.

    Works only inside the face outline, never on eyes, brows or lips, and never moves
    pixels: identity geometry is unchanged. Fine pore texture and compact dark
    marks (moles, scars) are carried through.
    """
    import cv2
    import numpy as np
    from PIL import ImageDraw
    pts=np.asarray(pts,dtype=np.float32)
    W,H=image.size
    w=float(np.ptp(pts[FACE_OVAL][:,0]))
    if w<40:return image
    region=Image.new('L',image.size,0);draw=ImageDraw.Draw(region)
    draw.polygon([tuple(p) for p in pts[FACE_OVAL]],fill=255)
    for group in _PROTECT:draw.polygon([tuple(p) for p in pts[group]],fill=0)
    region=np.asarray(region,dtype=np.float32)/255.
    import cv2 as _cv
    nose=np.zeros((H,W),np.uint8)
    _cv.fillConvexPoly(nose,_cv.convexHull(pts[NOSE].astype(np.int32)),1)
    nose=_cv.GaussianBlur(_cv.dilate(nose,np.ones((max(3,round(w*.03)),)*2,np.uint8)).astype(np.float32),(0,0),max(1.,w*.015))
    # Grow eye/brow/lip protection a little and feather everything.
    protect=1-region
    protect=cv2.dilate(protect,np.ones((max(3,round(w*.03)),)*2,np.uint8))
    skin=np.clip(region*(1-protect),0,1)
    inner=cv2.erode(skin,np.ones((max(3,round(w*.02)),)*2,np.uint8))
    skin=cv2.GaussianBlur(inner,(0,0),max(1.,w*.012))*np.asarray(region>0,np.float32)
    if skin.max()<=0:return image
    lab=cv2.cvtColor(np.asarray(image.convert('RGB')),cv2.COLOR_RGB2LAB).astype(np.float32)
    L,A,B=lab[:,:,0],lab[:,:,1],lab[:,:,2]
    def masked_blur(ch,m,sigma):
        return _fast_blur(ch*m,sigma)/np.maximum(_fast_blur(m,sigma),1e-3)
    big=max(3.,w*.07)
    # Estimate the underlying skin tone with highlights excluded (two passes).
    weight=(inner>.5).astype(np.float32)
    base=masked_blur(L,weight,big)
    for _ in range(2):
        weight=(inner>.5).astype(np.float32)*(L<base+3).astype(np.float32)
        base=masked_blur(L,np.maximum(weight,1e-4),big)
    baseA=masked_blur(A,np.maximum(weight,1e-4),big);baseB=masked_blur(B,np.maximum(weight,1e-4),big)
    fine=max(.8,w*.004)
    texture=L-cv2.GaussianBlur(L,(0,0),fine)
    # Facial form (nose, cheekbones, brow) at a scale glare streaks do not reach;
    # glare pixels are excluded from it so the form estimate is not lifted.
    sform=max(2.,w*.03)
    shading=masked_blur(L,np.maximum(inner,1e-4),sform)
    for _ in range(2):
        keep=np.maximum(inner*(L<shading+4).astype(np.float32),1e-4)
        shading=masked_blur(L,keep,sform)
    excess=cv2.GaussianBlur(L,(0,0),max(.8,w*.005))-shading
    shine=np.clip((excess-4.)/6.,0,1)
    grow=max(3,round(w*.01))
    shine=cv2.GaussianBlur(cv2.dilate(shine,np.ones((grow,grow),np.uint8)),(0,0),max(1.,w*.008))
    shine=shine*(1-nose)*.8*strength
    # Compact dark marks (moles/scars) are identity features: leave them alone.
    local=cv2.GaussianBlur(L,(0,0),max(1.,w*.006))
    marks=(((np.minimum(shading,base)-local)>12)&(shine<.2)).astype(np.uint8)
    count,labels,stats,_=cv2.connectedComponentsWithStats(marks)
    small=np.zeros(count,bool);small[1:]=stats[1:,cv2.CC_STAT_AREA]<(w*.08)**2
    marks=cv2.dilate(small[labels].astype(np.uint8),np.ones((3,3),np.uint8)).astype(np.float32)
    # Only glare is edited: its haze is replaced by the surrounding skin tone while
    # the pixel's own fine texture is kept in full. Everything else is untouched.
    newL=L*(1-shine)+(np.minimum(L,shading)+texture)*shine
    newA=A+(baseA-A)*shine
    newB=B+(baseB-B)*shine
    blend=skin*(1-marks)*np.clip(shine/.03,0,1)
    out=np.stack([newL,newA,newB],axis=2)
    new_rgb=cv2.cvtColor(np.clip(out,0,255).round().astype(np.uint8),cv2.COLOR_LAB2RGB).astype(np.float32)
    # Blend in RGB so every pixel outside the skin mask stays bit-for-bit original.
    orig=np.asarray(image.convert('RGB'),dtype=np.float32)
    rgb=orig+(new_rgb-orig)*blend[:,:,None]
    rgb=np.where(blend[:,:,None]>1e-3,rgb,orig)
    return Image.fromarray(np.clip(rgb,0,255).round().astype(np.uint8))



def _studio_finish(image: Image.Image, face, alpha: Image.Image | None = None) -> Image.Image:
    """Final-resolution clarity and detail sharpening (luminance only, halo-limited).

    Restores the crispness lost to camera softness and resampling. Colour ratios
    are kept; nothing is moved or synthesised.
    """
    import cv2
    import numpy as np
    from PIL import ImageDraw
    rgb=np.asarray(image.convert('RGB'),dtype=np.float32)
    L=rgb@np.array([.299,.587,.114],dtype=np.float32)
    fw=float(face[2]) if face is not None else image.width*.45
    # Three scales: facial structure, pores/strands, and pixel-level edges. A small
    # threshold keeps sensor noise from being amplified.
    if alpha is not None:
        # Compare against the subject only, so the backdrop beside the outline
        # does not make edge hair darker (an undershoot rim).
        am=np.asarray(alpha,dtype=np.float32)/255.
        blur=lambda x,sg:cv2.GaussianBlur(x*am,(0,0),sg)/np.maximum(cv2.GaussianBlur(am,(0,0),sg),1e-3)
    else:
        blur=lambda x,sg:cv2.GaussianBlur(x,(0,0),sg)
    clarity=L-blur(L,max(2.,fw*.012))
    mid=L-blur(L,1.8)
    detail=L-blur(L,.8)
    soft=lambda x,t:np.sign(x)*np.maximum(np.abs(x)-t,0)
    new=(L+np.clip(clarity*.30,-9,9)+np.clip(soft(mid,1.)*.55,-12,12)
         +np.clip(soft(detail,1.2)*1.3,-20,20))
    k=np.ones((3,3),np.uint8)
    new=np.clip(new,cv2.erode(L,k)-10,cv2.dilate(L,k)+10)
    if alpha is not None:
        # Sharpen the subject (hair included) but not across the cut-out edge,
        # where the old backdrop would create a halo.
        a=np.asarray(alpha,dtype=np.float32)/255.
        weight=cv2.GaussianBlur(cv2.erode(a,k,iterations=2),(0,0),1.)
    else:
        m=Image.new('L',image.size,0)
        if face is not None:
            x,y,w,h=face
            ImageDraw.Draw(m).ellipse((x-.5*w,y-.8*h,x+1.5*w,y+3*h),fill=255)
        else:
            m.paste(255,(0,0,image.width,image.height))
        weight=np.asarray(m.filter(ImageFilter.GaussianBlur(float(max(2,fw*.08)))),dtype=np.float32)/255.
    L2=L+(new-L)*weight
    gain=(L2+1)/(L+1)
    peak=np.maximum(rgb.max(axis=2),1.)
    gain=np.minimum(gain,255./peak)
    return Image.fromarray(np.clip(rgb*gain[:,:,None],0,255).round().astype(np.uint8))



@_above_shoulders
def _hair_tone(image: Image.Image, alpha: Image.Image | None, pts) -> Image.Image:
    """Deepen backlit, greyish hair (hair only: above the brows, outside the face)."""
    import cv2
    import numpy as np
    pts=np.asarray(pts,dtype=np.float32)
    rgb=np.asarray(image.convert('RGB'),dtype=np.float32)
    H,W=rgb.shape[:2]
    face=np.zeros((H,W),np.uint8)
    cv2.fillPoly(face,[pts[FACE_OVAL].round().astype(np.int32)],1)
    w=float(np.ptp(pts[FACE_OVAL][:,0]))
    face=cv2.dilate(face,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(max(3,round(w*.04))|1,)*2))
    brow=float(pts[[105,334,66,296]][:,1].min())
    L=rgb@np.array([.299,.587,.114],dtype=np.float32)
    lab=cv2.cvtColor(np.clip(rgb,0,255).astype(np.uint8),cv2.COLOR_RGB2LAB).astype(np.float32)
    chroma=np.hypot(lab[:,:,1]-128,lab[:,:,2]-128)
    skin=(face>0)&(np.arange(H)[:,None]>brow)
    if skin.sum()<50:return image
    skin_L=float(np.median(L[skin]));skin_c=float(np.median(chroma[skin]))
    # Hair only: clearly darker and less saturated than this person's own skin,
    # so forehead skin above the landmark outline is never darkened.
    hairlike=np.clip((skin_L*.62-L)/(skin_L*.12),0,1)*np.clip((skin_c*.75-chroma)/max(2.,skin_c*.25),0,1)
    region=((face==0)&(np.arange(H)[:,None]<brow)).astype(np.float32)*hairlike
    if alpha is not None:region*=np.asarray(alpha,dtype=np.float32)/255.
    region=cv2.GaussianBlur(region,(0,0),max(1.,w*.01))
    if region.max()<=0:return image
    target=255.*(L/255.)**1.22
    gain=np.clip((target+1)/(L+1),.7,1.)
    gain=1+(gain-1)*region
    return Image.fromarray(np.clip(rgb*gain[:,:,None],0,255).round().astype(np.uint8))


SKIN_SAT_MIN=.8   # skin keeps at least this share of the face's own saturation
HAIRLINE_FADE=.02 # hair steps fade in over this distance from skin (/ face width)


def _hair_zone(rgb, a, pts) -> dict | None:
    """Where this person's hair is, with the face and every patch of skin
    connected to it excluded (forehead, temples, ears)."""
    import cv2
    import numpy as np
    pts=np.asarray(pts,dtype=np.float32)
    H,W=rgb.shape[:2]
    w=float(np.ptp(pts[FACE_OVAL][:,0]))
    face=np.zeros((H,W),np.uint8)
    cv2.fillPoly(face,[pts[FACE_OVAL].round().astype(np.int32)],1)
    face=cv2.dilate(face,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(max(3,round(w*.025))|1,)*2))
    brow=float(pts[[105,334,66,296]][:,1].min())
    eye_h=float(pts[152][1]-pts[10][1])
    L=rgb@np.array([.299,.587,.114],dtype=np.float32)
    lab=cv2.cvtColor(np.clip(rgb,0,255).astype(np.uint8),cv2.COLOR_RGB2LAB).astype(np.float32)
    chroma=np.hypot(lab[:,:,1]-128,lab[:,:,2]-128)
    skin=(face>0)&(np.arange(H)[:,None]>brow)&(a>.9)
    if skin.sum()<50:return None
    skin_L=float(np.median(L[skin]));skin_c=float(np.median(chroma[skin]))
    rows=np.arange(H)[:,None]
    # Down the sides to eye level (temples/sideburns); skin is protected below.
    eye_y=float(pts[[33,133,362,263]][:,1].mean())
    upper=np.clip((eye_y-.06*eye_h-rows)/max(1.,.05*eye_h),0,1)*np.ones((1,W),np.float32)
    # Confident hair body and its local colour.
    body=((L<skin_L*.55)&(chroma<max(6.,skin_c*.6))&(face==0)&(a>.9)).astype(np.float32)*(upper>.5)
    if body.sum()<50:return None
    # One consistent hair colour (the person's own darkest hair), so the whole
    # head of hair reads evenly instead of as a dark rim around lighter hair.
    body_px=rgb[body>0];body_L=L[body>0]
    hair=np.median(body_px[body_L<=np.percentile(body_L,40)],axis=0).astype(np.float32)
    hair_L=float(hair@np.array([.299,.587,.114],dtype=np.float32))
    near_body=np.clip(cv2.GaussianBlur(body,(0,0),max(2.,w*.07))/.012,0,1)
    # Skin is both saturated and in the skin brightness range; backlit tips are
    # paler and greyer, so they pass while forehead or temple skin does not.
    skin_like=(np.clip((chroma-skin_c*.6)/max(2.,skin_c*.25),0,1)
               *np.clip(1-np.abs(L-skin_L)/max(8.,skin_L*.35),0,1))
    # Hairline-aware skin protection: every pixel connected to the face's own skin
    # through skin-coloured pixels (forehead, temples, ears) is never changed,
    # even where shading makes it dark.
    # Shading darkens skin and lowers its chroma but keeps its hue, so match on
    # hue angle with a relative chroma floor.
    hue=np.degrees(np.arctan2(lab[:,:,2]-128,lab[:,:,1]-128))
    skin_hue=float(np.degrees(np.arctan2(np.median(lab[:,:,2][skin]-128),np.median(lab[:,:,1][skin]-128))))
    hue_diff=np.abs((hue-skin_hue+180)%360-180)
    # Curly hair is strongly textured; skin, even in shadow, is smooth.
    ts=max(1.,w*.006)
    mean=cv2.GaussianBlur(L,(0,0),ts)
    texture_sd=np.sqrt(np.maximum(cv2.GaussianBlur(L*L,(0,0),ts)-mean*mean,0))
    smooth=texture_sd<max(3.,float(np.median(texture_sd[skin]))*2.)
    # Shaded skin loses chroma roughly in step with brightness; grey hair does not
    # keep up, so the chroma floor scales with each pixel's own brightness.
    chroma_floor=np.maximum(3.,skin_c*.6*np.minimum(1.,L/max(skin_L,1.)))
    # Saturation (max-min)/max does not change when skin is merely shaded (shadow
    # often raises it), but thin hair over skin at the hairline lowers it. So the
    # hairline's hair/skin mix is not claimed as skin, while shaded skin still is.
    sm=cv2.GaussianBlur(rgb,(0,0),1.)
    peak=sm.max(axis=2)
    sat=(peak-sm.min(axis=2))/np.maximum(peak,1.)
    skin_sat=float(np.median(sat[skin]))
    hue_ok=((hue_diff<20)&(L>skin_L*.35)&(L<skin_L*1.25)&(chroma>chroma_floor)
            &(sat>skin_sat*SKIN_SAT_MIN)&(a>.5))
    # Smooth skin may bridge a few pixels across a hard shadow edge, but not
    # into a wide textured (curly) hair area.
    r=max(3,round(w*.02))
    bridge=cv2.dilate((hue_ok&smooth).astype(np.uint8),cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*r+1,)*2))
    skinish=(bridge>0)&hue_ok
    count,labels=cv2.connectedComponents(skinish.astype(np.uint8),connectivity=8)
    seeds=np.unique(labels[(face>0)&skinish])
    seeds=seeds[seeds>0]
    protected=np.isin(labels,seeds).astype(np.uint8)
    # Marks inside skin (moles, scars, blemishes) are skin too: any small patch
    # enclosed by protected skin or the face, not reaching the backdrop, is protected.
    free=((protected==0)&(face==0)).astype(np.uint8)
    n_free,free_labels,stats,_=cv2.connectedComponentsWithStats(free,connectivity=4)
    edge=(a<.05).copy();edge[[0,-1],:]=True;edge[:,[0,-1]]=True
    open_=np.zeros(n_free,bool);open_[np.unique(free_labels[edge&(free>0)])]=True
    enclosed=(~open_)&(stats[:,cv2.CC_STAT_AREA]<(w*.12)**2);enclosed[0]=False
    protected[enclosed[free_labels]]=1
    protected=cv2.dilate(protected,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(max(3,round(w*.008))|1,)*2))
    to_edge=cv2.distanceTransform((a>.05).astype(np.uint8),cv2.DIST_L2,5)
    allowed=((face==0)&(protected==0)).astype(np.float32)
    # Fade in over a few pixels from protected skin, so the hairline stays a soft
    # hair-to-skin transition instead of a cut edge.
    fade=np.clip(cv2.distanceTransform(allowed.astype(np.uint8),cv2.DIST_L2,5)/max(1.,w*HAIRLINE_FADE),0,1)
    return dict(L=L,w=w,hair=hair,hair_L=hair_L,skin_L=skin_L,to_edge=to_edge,allowed=allowed,
                zone=near_body*upper*allowed*fade*(1-skin_like)*np.clip(a/.5,0,1))


@_above_shoulders
def _hair_tips(image: Image.Image, alpha: Image.Image | None, pts) -> Image.Image:
    """Even out backlit hair to the person's own darkest hair colour.

    Backlighting and wall bounce leave curls (especially the outer tips)
    beige-grey. Only hair pixels above the brows, outside the face and not
    skin-coloured are changed, and their curl texture is kept.
    """
    import cv2
    import numpy as np
    if alpha is None:return image
    rgb=np.asarray(image.convert('RGB'),dtype=np.float32)
    zone=_hair_zone(rgb,np.asarray(alpha,dtype=np.float32)/255.,pts)
    if zone is None:return image
    L,w,hair,hair_L=zone['L'],zone['w'],zone['hair'],zone['hair_L']
    lighter=np.clip((L-hair_L-4.)/16.,0,1)
    # Pale pixels are recoloured only at the head's outline (backlit tips), never
    # inside the head, where a pale patch could be a skin highlight.
    at_outline=np.clip((w*.07-zone['to_edge'])/(w*.02),0,1)
    pale=np.clip((L-zone['skin_L']*.9)/(zone['skin_L']*.15),0,1)
    weight=zone['zone']*lighter*(1-pale*(1-at_outline))
    # Soften, then re-apply the hard exclusions so nothing bleeds into skin.
    weight=cv2.GaussianBlur(weight,(0,0),1.)*zone['allowed']
    if weight.max()<=0:return image
    # Keep curl texture (local light/dark variation) on top of the hair colour.
    # Measured against nearby hair only: at the outline a plain blur would mix in
    # the backdrop and turn edge hair into a black rim.
    a=np.asarray(alpha,dtype=np.float32)/255.
    ts=max(1.,w*.006)
    texture=L-cv2.GaussianBlur(L*a,(0,0),ts)/np.maximum(cv2.GaussianBlur(a,(0,0),ts),1e-3)
    new_L=np.clip(hair_L+texture*.7,0,255)
    target=hair[None,None,:]*(np.maximum(new_L,1.)/max(hair_L,1.))[:,:,None]
    out=rgb+(target-rgb)*weight[:,:,None]
    return Image.fromarray(np.clip(out,0,255).round().astype(np.uint8))


# Curl definition (studio look). Scale is relative to the face width in source
# pixels; strength is a relative (Weber) brightness change on hair only.
CURL_SIGMA=.0018   # coil highlight width / face width
CURL_GAIN=7.       # highlight lift per unit of measured coil contrast
CURL_MAX=.8        # cap on any single highlight lift
CURL_GAP=.4        # how much the dark gaps between coils are deepened
CURL_CALM=.8       # pixel speckle smoothing (output px) under the highlights
CURL_EDGE=.004     # untouched band at the cut-out outline / face width


def _strand_map(image: Image.Image, box, size, face_w: float):
    """Curl highlights already in the source: thin bright arcs along the coils.

    Measured at source resolution (where single coils are still resolved) and
    mapped onto the output crop. Bright *lines* are kept and bright dots (sensor
    speckle) are rejected, so the result follows the person's own curl pattern.
    """
    import cv2
    import numpy as np
    W,H=image.size
    left,top,right,bottom=box
    scale=size[0]/max(1.,right-left)
    sigma=max(1.,.7/scale,face_w*CURL_SIGMA)
    m=int(np.ceil(4*sigma*1.5))+2
    x0,y0=max(0,int(np.floor(left))-m),max(0,int(np.floor(top))-m)
    x1,y1=min(W,int(np.ceil(right))+m),min(H,int(np.ceil(bottom))+m)
    if x1-x0<16 or y1-y0<16:return None
    L=np.asarray(image.crop((x0,y0,x1,y1)).convert('L'),dtype=np.float32)
    line=np.zeros_like(L);gap=np.zeros_like(L)
    for s in (sigma,sigma*1.5):
        g=cv2.GaussianBlur(L,(0,0),s)
        xx=cv2.Sobel(g,cv2.CV_32F,2,0,ksize=3);yy=cv2.Sobel(g,cv2.CV_32F,0,2,ksize=3)
        xy=cv2.Sobel(g,cv2.CV_32F,1,1,ksize=3)
        tr=xx+yy;d=np.sqrt((xx-yy)**2+4*xy*xy)
        l1,l2=(tr-d)/2,(tr+d)/2
        line=np.maximum(line,(np.maximum(-l1,0)-np.maximum(-l2,0))*s*s/4)
        gap=np.maximum(gap,(np.maximum(l2,0)-np.maximum(l1,0))*s*s/4)
    # Weber contrast: the same coil reads alike on dark and on light hair.
    local=cv2.GaussianBlur(L,(0,0),sigma*4)+8.
    out=[]
    for m_ in (line/local,gap/local):
        mapped=Image.fromarray(m_.astype(np.float32),'F').crop((left-x0,top-y0,right-x0,bottom-y0))
        out.append(np.clip(np.asarray(mapped.resize(size,Image.Resampling.LANCZOS),dtype=np.float32),0,None))
    return np.stack(out)


@_above_shoulders
def _hair_curls(image: Image.Image, alpha: Image.Image | None, pts, strands) -> Image.Image:
    """Define curls: lift the source's own coil highlights and calm speckle in the hair.

    Only hair pixels change: the face, forehead, temples and ears are excluded by
    the same protection as the hair colour step. A thin band at the cut-out
    outline is left alone so old backdrop between curls is not brightened.
    """
    import cv2
    import numpy as np
    if alpha is None or strands is None:return image
    rgb=np.asarray(image.convert('RGB'),dtype=np.float32)
    zone=_hair_zone(rgb,np.asarray(alpha,dtype=np.float32)/255.,pts)
    if zone is None:return image
    L,w=zone['L'],zone['w']
    inner=np.clip((zone['to_edge']-w*CURL_EDGE)/max(1.,w*.02),0,1)
    weight=cv2.GaussianBlur(zone['zone']*inner,(0,0),1.)*zone['allowed']*(inner>0)
    if weight.max()<=0:return image
    # Calm pixel speckle, then lift the coil highlights.
    base=L+(cv2.GaussianBlur(L,(0,0),CURL_CALM)-L)*weight
    # Lift only where the neighbourhood is hair-dark: where hair thins over skin
    # (temples, hairline) the skin between strands is not a curl highlight.
    local=cv2.GaussianBlur(L,(0,0),max(1.,w*.01))
    hairness=np.clip((zone['skin_L']*.6-local)/max(1.,zone['skin_L']*.2),0,1)
    lift=np.clip(strands[0]*CURL_GAIN,0,CURL_MAX)*hairness
    sink=np.clip(strands[1]*CURL_GAIN*CURL_GAP,0,.6)
    new_L=base*(1+lift*weight)*(1-sink*weight)
    gain=(new_L+1)/(L+1)
    gain=np.minimum(gain,255./np.maximum(rgb.max(axis=2),1.))
    return Image.fromarray(np.clip(rgb*gain[:,:,None],0,255).round().astype(np.uint8))


# Studio black for dark hair: target base brightness of the hair colour, the
# hair-colour brightness range where it fades out (lighter hair keeps its own
# colour), and how much of a warm/cool lighting cast is removed from near-black hair.
HAIR_BLACK_L=24.
HAIR_BLACK_FADE=(45.,70.)
HAIR_NEUTRAL=.8


@_above_shoulders
def _hair_depth(image: Image.Image, alpha: Image.Image | None, pts) -> Image.Image:
    """Deepen already-dark hair to a neutral studio black.

    Only for hair that is black or very dark brown to begin with; lighter hair
    keeps its colour. Curl highlights scale with it, so their relative contrast
    stays. The face, forehead, temples and ears are protected as in the other
    hair steps.
    """
    import cv2
    import numpy as np
    if alpha is None:return image
    rgb=np.asarray(image.convert('RGB'),dtype=np.float32)
    zone=_hair_zone(rgb,np.asarray(alpha,dtype=np.float32)/255.,pts)
    if zone is None:return image
    hair_L=zone['hair_L']
    lo,hi=HAIR_BLACK_FADE
    amount=float(np.clip((hi-hair_L)/(hi-lo),0,1))
    if amount<=0 or hair_L<=HAIR_BLACK_L:return image
    lab=cv2.cvtColor(np.clip(zone['hair'],0,255).astype(np.uint8).reshape(1,1,3),cv2.COLOR_RGB2LAB).astype(np.float32)[0,0]
    hair_c=float(np.hypot(lab[1]-128,lab[2]-128))
    # A small cast on black hair is lighting; a clear hue (brown, auburn) is kept.
    neutral=HAIR_NEUTRAL*float(np.clip((14.-hair_c)/8.,0,1))
    L=zone['L'][:,:,None]
    target=(L+(rgb-L)*(1-neutral))*(HAIR_BLACK_L/hair_L)
    weight=(cv2.GaussianBlur(zone['zone'],(0,0),1.)*zone['allowed']*amount)[:,:,None]
    out=rgb+(target-rgb)*weight
    return Image.fromarray(np.clip(out,0,255).round().astype(np.uint8))


class PhotoValidationError(ValueError):
    def __init__(self,message: str,warnings: list[dict]):
        super().__init__(message)
        self.warnings=warnings


def _add_warning(report: dict,code: str,message: str,severity: str='warning'):
    warnings=report.setdefault('warnings',[])
    if not any(item['code']==code for item in warnings):
        warnings.append({'code':code,'severity':severity,'message':message})


def _validate_foreground(foreground: Image.Image,source_size,report: dict):
    import numpy as np
    import cv2
    if foreground.mode!='RGBA':
        raise RuntimeError('Background model returned no usable transparency mask.')
    if foreground.size!=source_size:
        raise RuntimeError('Background model returned the wrong image dimensions; no result was used.')
    alpha=np.asarray(foreground.getchannel('A'))
    coverage=float((alpha>180).mean())
    if coverage<.02 or coverage>.98:
        raise RuntimeError('Background separation is unreliable for this photo. Try a clearer portrait or keep the original background.')
    if float(((alpha>25)&(alpha<230)).mean())>.3:
        _add_warning(report,'uncertain_segmentation','Subject edges are uncertain. Review hair, ears and clothing before printing.')
    count,_,stats,_=cv2.connectedComponentsWithStats((alpha>180).astype('uint8'))
    areas=sorted((int(row[cv2.CC_STAT_AREA]) for row in stats[1:]),reverse=True)
    if len(areas)>1 and areas[1]>areas[0]*.08:
        _add_warning(report,'segmentation_fragments','The foreground contains separate large regions. Check for background remnants or extra subjects.')


def _tune_face(image: Image.Image, face, *, natural_retouch: bool = False,
               alpha: Image.Image | None = None) -> Image.Image:
    """One common tone/detail finish, with optional protected skin-noise cleanup."""
    if face is None:return image
    if natural_retouch:
        image=_retouch_skin(image,face)
    return _conservative_finish(image,face,alpha)


def _composite_on_background(image: Image.Image, alpha: Image.Image, colour) -> Image.Image:
    """Recover true foreground colour in soft edges, then blend; never change the mask."""
    return Image.composite(_clean_edges(image,alpha),Image.new('RGB',image.size,colour),alpha)


def _clean_edges(image: Image.Image, alpha: Image.Image) -> Image.Image:
    """Recover true foreground colour in soft edges so the cut-out suits any backdrop."""
    import cv2
    import numpy as np
    rgb=np.asarray(image,dtype=np.float32)
    opacity=np.asarray(alpha,dtype=np.float32)/255.
    background=opacity<.02
    edge=(opacity>.02)&(opacity<.98)
    if background.any() and edge.any():
        corrected=None
        try:
            from pymatting import estimate_foreground_ml
            fg=estimate_foreground_ml(rgb/255.,opacity.astype(np.float64))*255.
            corrected=rgb.copy();corrected[edge]=fg[edge]
        except Exception:
            corrected=None
        if corrected is None:
            distance,labels=cv2.distanceTransformWithLabels((~background).astype('uint8'),cv2.DIST_L2,5,labelType=cv2.DIST_LABEL_PIXEL)
            colours=np.zeros((int(labels.max())+1,3),dtype=np.float32)
            colours[labels[background]]=rgb[background]
            nearby_background=colours[labels]
            near=edge&(distance<=4)
            recovered=(rgb-nearby_background*(1-opacity[:,:,None]))/np.maximum(opacity[:,:,None],.05)
            corrected=rgb+np.clip(recovered-rgb,-32,32)*near[:,:,None]
        # Semi-transparent edge pixels still carry backdrop colour when the source is
        # soft. Pull them toward the nearby opaque subject colour (hair, skin, cloth)
        # in proportion to their transparency, so edges read clean and dark.
        solid=(opacity>.98).astype(np.float32)
        sigma=max(1.5,max(image.size)*.004)
        inner=cv2.GaussianBlur(rgb*solid[:,:,None],(0,0),sigma)/np.maximum(cv2.GaussianBlur(solid,(0,0),sigma)[:,:,None],1e-3)
        have=cv2.GaussianBlur(solid,(0,0),sigma)>.02
        pull=(np.clip(1-opacity,0,1)*.8)[:,:,None]*(edge&have)[:,:,None]
        corrected=corrected*(1-pull)+inner*pull
        image=Image.fromarray(np.clip(corrected,0,255).round().astype('uint8'))
    return image


GREY_SAT_MAX=12       # 95th-percentile chroma below this: black-and-white photo
EYE_CONTRAST_MIN=8.   # luminance std inside the eye openings; tinted lenses flatten it
LOW_DPI=250           # source pixels per print inch below which a soft print is likely
FACE_LUMA_MIN=50.     # mean face luminance below this: face too dark to print


def _check_capture(image: Image.Image, geometry, report: dict):
    """Problems only a new photo can fix: black-and-white, covered eyes, dark face."""
    import numpy as np
    sample=image.convert('RGB'); sample.thumbnail((800,800))
    px=np.asarray(sample).astype(np.int16)
    if np.percentile(px.max(2)-px.min(2),95)<GREY_SAT_MAX:   # chroma (HSV saturation is noisy in shadows)
        _add_warning(report,'not_colour','This is a black-and-white photo. Passport photos must be in colour; use a colour original.','error')
    if not geometry or 'points' not in geometry:
        return
    A=np.asarray(image.convert('L'),np.float32); P=np.asarray(geometry['points'])
    def patch(idx):
        q=P[idx]; x0,y0=np.floor(q.min(0)).astype(int); x1,y1=np.ceil(q.max(0)).astype(int)
        return A[max(0,y0):y1+1,max(0,x0):x1+1].ravel()
    eyes=np.concatenate([patch([33,133,159,145,160,144,158,153]),patch([362,263,386,374,385,380,387,373])])
    if eyes.size>=20 and eyes.std()<EYE_CONTRAST_MIN:
        _add_warning(report,'eyes_obscured','The eyes are not clearly visible, as with sunglasses or tinted lenses. Remove them and retake the photo with the eyes open and visible.','error')
    fx,fy,fw,fh=geometry['face']; H,W=A.shape
    core=A[int((fy+.3*fh)*H):int((fy+.9*fh)*H),int((fx+.2*fw)*W):int((fx+.8*fw)*W)]
    if core.size and core.mean()<FACE_LUMA_MIN:
        _add_warning(report,'face_underexposed','The face is too dark to show its features clearly. Retake facing a window or light, with no bright light behind you.','error')


ORIGINAL_FRAME='original'


def render_photo(raw: bytes, *, preset: str = "35x45", background: str = "original",
                 bg_color: str = "#ffffff", brightness: float = 1.0,
                 contrast: float = 1.0, sharpness: float = 1.0,
                 zoom: float = 1.0, offset_x: float = 0.0, offset_y: float = 0.0,
                 face_centered: bool = True, auto_retouch: bool = True,
                 diagnostics: dict | None = None, natural_retouch: bool = False,
                 straighten: bool = False, shoulder_balance: bool = False,
                 refine_framing: bool = False, framing_style: str = 'strict') -> Image.Image:
    # ORIGINAL_FRAME keeps the uploaded photo's own size and shape: only the
    # background (and optional skin finish) changes; no crop, tilt or body edits.
    keep_frame=preset==ORIGINAL_FRAME
    if preset not in PRESETS and not keep_frame:
        raise ValueError("Unknown size preset")
    if keep_frame:
        straighten=False;shoulder_balance=False;face_centered=True
    if background not in {"original", "solid", "transparent"}:
        raise ValueError("Unknown background mode")
    # A transparent cut-out is processed exactly like a replaced background;
    # only the last step differs, so any colour can be put behind it later.
    cutout=background=='transparent'
    if cutout:
        background='solid'
        bg_color='#ffffff'
    if framing_style not in {"balanced", "strict"}:
        raise ValueError("Unknown framing style")
    _STYLE.value=framing_style
    _STYLE.key=preset
    for name, val, lower, upper in (("brightness", brightness, .5, 1.5),
                                    ("contrast", contrast, .5, 1.5),
                                    ("sharpness", sharpness, .5, 2.0),
                                    ("zoom", zoom, 1.0, 2.5),
                                    ("offset_x", offset_x, -1., 1.),
                                    ("offset_y", offset_y, -1., 1.)):
        if not lower <= val <= upper:
            raise ValueError(f"{name} must be between {lower} and {upper}")
    report=diagnostics if diagnostics is not None else {}
    report.clear()
    report['warnings']=[]
    if background=='solid':_rgb(bg_color)
    image=load_photo(raw); tilt=None
    width,height=image.size if keep_frame else photo_pixels(PRESETS[preset])
    if min(image.size)<128:
        _add_warning(report,'insufficient_resolution','Upload a higher-resolution portrait; this photo is too small for reliable processing.','error')
        raise PhotoValidationError('The photo resolution is too low.',report['warnings'])
    geometry=_landmark_geometry(image)
    if geometry and geometry.get('face'):
        face=geometry['face'];count=geometry['count']
        report.update(face_count=count,possible_extra_faces=0,face_detection_available=True,landmarks=True)
    else:
        geometry=None
        face=_face_box(image,diagnostics=report)
        count=report.get('face_count',1 if face is not None else 0)
    if report.get('possible_extra_faces',0):
        _add_warning(report,'possible_extra_face','A small additional face-like region could not be verified. Check that no other person is visible.')
    if count>1:
        _add_warning(report,'multiple_faces','More than one face was detected. Upload a photo containing only the intended person.','error')
        raise PhotoValidationError('Use a portrait containing one person.',report['warnings'])
    if face is None:
        code='face_detection_unavailable' if report.get('face_detection_available') is False else 'missing_face'
        _add_warning(report,code,'A single front-facing face could not be confirmed. Framing and pose need human review.')
        if report.get('face_detection_available') and _profile_pose_detected(image):
            _add_warning(report,'turned_face','A side-facing pose may be present. Use a front-facing portrait rather than reconstructing hidden features.')
    else:
        fx,fy,fw,fh=map(float,face)
        if fw*image.width<180 or fh*image.height<180:
            _add_warning(report,'low_face_resolution','The face occupies too few source pixels for a detailed print. Use a closer, higher-resolution source.')
        if fx-.2*fw<0 or fx+1.2*fw>1 or fy-.6*fh<0 or fy+1.1*fh>1:
            _add_warning(report,'head_near_edge','The estimated head region reaches an image edge. Check that hair, chin and both ears are fully visible.')
        if geometry is not None:
            angle=geometry['roll']
            report['pose']={'roll':round(angle,1),'yaw':None if geometry['yaw'] is None else round(geometry['yaw'],1),
                            'pitch':None if geometry['pitch'] is None else round(geometry['pitch'],1)}
            if straighten and .8<=abs(angle)<=20:
                # Rigid whole-photo rotation: face proportions are untouched.
                tilt=(image,angle,geometry['eye_mid'])
                image=_rotate_upright(image,angle,geometry['eye_mid'])
                rotated=_landmark_geometry(image)
                if rotated and rotated.get('face') and abs(rotated['roll'])<abs(angle):
                    geometry=rotated;face=rotated['face'];report['pose']['roll_corrected']=round(angle,1)
                    report['rotated_canvas']=True
                else:
                    _add_warning(report,'uncertain_straightening','Tilt correction could not be verified. The original angle has been retained.')
            elif abs(angle)>20:
                _add_warning(report,'excessive_tilt','The head is tilted more than 20°. Retake the photo upright; a large rotation is not applied.')
            elif not straighten and abs(angle)>=2:
                _add_warning(report,'tilt_review',f'The head is tilted about {abs(angle):.0f}°. Enable tilt correction to level it.')
            yaw,pitch=geometry['yaw'],geometry['pitch']
            import numpy as np
            # Turn: the angle estimate plus left/right face widths around the nose
            # (a turned head shows more of one cheek and hides one ear).
            pts_=np.asarray(geometry['points'])
            lw,rw=pts_[1][0]-pts_[234][0],pts_[454][0]-pts_[1][0]
            asym=max(lw,rw)/max(1.,min(lw,rw))
            report['pose']['face_asymmetry']=round(float(asym),2)
            if (yaw is not None and abs(yaw)>TURN_MAX) or asym>ASYM_MAX:
                side='left' if lw<rw else 'right'
                _add_warning(report,'head_turned',f"The head is turned to the side (about {abs(yaw or 0):.0f}°; one cheek appears {(asym-1)*100:.0f}% wider), so the ear on the image's {side} side may be hidden. Passport photos need a straight-on face with both ears' positions visible. Turning a head would mean inventing the hidden side of the face, so it is not corrected: retake facing the camera squarely.")
            if pitch is not None and not -CHIN_RAISED_MAX<=pitch<=CHIN_LOWERED_MAX:
                _add_warning(report,'head_pitched',f"The chin looks {'raised' if pitch<0 else 'lowered'}. This cannot be corrected without reshaping the face; retake with the chin level and eyes looking straight at the camera.")
        else:
            angle=_eye_line_angle(image,face)
            if angle is None:
                _add_warning(report,'uncertain_eyes','Both eye positions could not be verified. Review for a turned face, obstruction or unsuitable pose.')
            elif abs(angle)>10:
                _add_warning(report,'excessive_tilt','The eye line suggests substantial tilt. A new upright portrait is preferable to a large correction.')
            if straighten and angle is not None and 3<=abs(angle)<=10:
                verification=image.copy()
                verification.thumbnail((1000,1000))
                second_angle=_eye_line_angle(verification,face)
                if second_angle is not None and abs(second_angle-angle)<=1.5:
                    image,face=_straighten_portrait(image,face)
                else:
                    _add_warning(report,'uncertain_straightening','Eye-line estimates disagree. The original angle has been retained.')
            elif angle is not None and abs(angle)>=3:
                _add_warning(report,'tilt_review','The eye line may be tilted. The original head orientation has been preserved.')
    _check_capture(image,geometry if face is not None else None,report)
    if natural_retouch:
        _add_warning(report,'natural_retouch_enabled','Studio skin cleanup removed shine and evened tone. Facial shape, moles and scars are unchanged; check the document authority’s editing rules.')
    load_width,load_height=image.size
    # Hair outline strands are only looked for above the eye line.
    hair_limit=None
    if geometry is not None:
        hair_limit=float(geometry['eye_mid'][1])
    elif face is not None:
        hair_limit=float((face[1]+EYE_IN_FACE*face[3])*image.height)
    foreground=None
    if background=='solid':
        foreground=_cached_foreground(image,hair_limit,tilt)
        _validate_foreground(foreground,image.size,report)
    elif refine_framing:
        try:
            foreground=_cached_foreground(image,hair_limit,tilt)
            _validate_foreground(foreground,image.size,report)
        except (RuntimeError,ImportError):
            foreground=None
            _add_warning(report,'optional_segmentation_unavailable','Hair-aware framing is unavailable. The original background and conservative crop are retained.')
    if not face_centered:
        _add_warning(report,'manual_framing','Automatic head-centred framing is disabled. Verify that the full head remains visible.')
    pose_status='not-adjusted'
    if foreground is not None and face is not None:
        slope,pose=_shoulder_slope(foreground,face)
        if pose=='corrected':
            _add_warning(report,'uneven_shoulders','The shoulders appear uneven. The original posture is preserved by default; consider a new front-facing photograph.')
        elif pose=='unavailable':
            _add_warning(report,'shoulders_unverified','Both shoulder contours could not be verified. Review posture manually.')
        if shoulder_balance and background=='solid':
            foreground,pose_status=_level_shoulders(foreground,face)
            _add_warning(report,'body_adjustment_enabled','Optional torso adjustment is enabled. Review the result; this is not a document-compliance guarantee.')
            if pose_status=='corrected':
                report['warnings']=[w for w in report['warnings'] if w['code'] not in ('uneven_shoulders','body_adjustment_enabled')]
                _add_warning(report,'shoulders_levelled','Shoulders were levelled automatically; the head and face are unchanged. Review before printing.')
                image=Image.alpha_composite(Image.new('RGBA',image.size,(*_rgb(bg_color),255)),foreground).convert('RGB')
    report['shoulders']=pose_status
    if background=='original':
        import numpy as np
        band=np.asarray(image.crop((0,0,image.width,max(1,image.height//10))),dtype=float)
        if float(np.max(band.std(axis=(0,1))))>12:
            _add_warning(report,'background_review','The upper background is not uniform. Check the required background colour or choose replacement.')
    measured_head_top=_subject_head_top(foreground,face) if foreground is not None and face is not None else None
    pixel_head_top=_pixel_head_top(image,face) if face is not None else None
    head_top_hint=measured_head_top if measured_head_top is not None else pixel_head_top
    if face is not None and head_top_hint is None:
        _add_warning(report,'head_boundary_review','The top of the head could not be located reliably. Conservative framing is retained; check the hair and headroom.')
    if measured_head_top is not None and measured_head_top<image.height*.015:
        _add_warning(report,'hair_at_edge','Hair may already be clipped at the top of the source. Missing hair is not reconstructed.')
    crop_face=face; pad_x=0
    if (not keep_frame and background=='solid' and foreground is not None and face is not None and face_centered
            and zoom==1 and offset_y==0 and head_top_hint is not None):
        source_h=image.height
        image,foreground,added=_extend_body(image,foreground,face,head_top_hint,(width,height))
        if added:
            r=source_h/image.height
            crop_face=(face[0],face[1]*r,face[2],face[3]*r)
        source_w=image.width
        image,foreground,pad_x=_extend_sides(image,foreground,crop_face,head_top_hint,(width,height))
        if pad_x:
            r=source_w/image.width
            crop_face=((crop_face[0]*source_w+pad_x)/image.width,crop_face[1],crop_face[2]*r,crop_face[3])
            added=True
            _add_warning(report,'body_extended','The photo ended too close to the shoulders for this size, so the clothing was continued downward. The head and face are unchanged; check the document authority’s editing rules.')
    if keep_frame:
        box=(0,0,image.width,image.height)
    else:
        try:
            box=_smart_crop_box(image,(width,height),crop_face if face_centered else None,zoom=zoom,offset_x=offset_x,offset_y=offset_y,head_top_hint=head_top_hint,allow_top_pad=background=='solid' and foreground is not None,head_span=((geometry['span'][0]+pad_x)/image.width,(geometry['span'][1]+pad_x)/image.width) if geometry else None)
        except ValueError as exc:
            _add_warning(report,'insufficient_framing',str(exc),'error')
            raise PhotoValidationError(str(exc),report['warnings']) from exc
    if (not keep_frame and background=='solid' and foreground is not None and face is not None and face_centered
            and zoom==1 and offset_x==0 and offset_y==0):
        cf=crop_face
        row0=(cf[1]+CHIN_IN_FACE*cf[3]+BODY_CHIN_GAP*cf[3])*image.height
        image,foreground=_fill_body_to_frame(image,foreground,box,row0,cf)
    if measured_head_top is not None and not keep_frame:
        actual_headroom=(measured_head_top-box[1])/max(1,box[3]-box[1])
        if actual_headroom>.18 or actual_headroom<.025:
            _add_warning(report,'headroom_review','Check the space above the hair. Hair-aware framing or the framing controls may improve this crop.')
    if face is not None and face_centered and not keep_frame:
        spec=_styled_preset(preset,framing_style)
        framing=_framing_report(box,crop_face,head_top_hint,(image.width,image.height),spec)
        report['framing']=framing
        lo,hi=spec.head_range
        if not framing['head_ok']:
            _add_warning(report,'head_size_out_of_range',f"Head height is {framing['head_ratio']*100:.0f}% of the photo; {spec.name} expects {lo*100:.0f}–{hi*100:.0f}%. Use a wider source or adjust zoom.")
        if not framing['eyes_ok']:
            elo,ehi=spec.eye_range
            _add_warning(report,'eye_position_out_of_range',f"Eye line is {framing['eye_from_bottom']*100:.0f}% from the bottom; {spec.name} expects {elo*100:.0f}–{ehi*100:.0f}%. Adjust the vertical position.")
    if auto_retouch and natural_retouch and geometry is not None:
        import numpy as np
        image=_studio_skin(image,np.asarray(geometry['points'])+np.array([pad_x,0]),GLARE_STRENGTH)
    strands=None
    if auto_retouch and natural_retouch and geometry is not None and background=='solid' and foreground is not None:
        strands=_strand_map(image,box,(width,height),float(geometry['face'][2])*load_width)
    # Print sharpness depends on how many source pixels the crop holds: under
    # ~250 per inch the enlargement shows. Say what size of photo would do.
    spec_=PRESETS.get(preset); up=height/max(1.,box[3]-box[1])
    eff_dpi=(box[3]-box[1])/(spec_.height_mm/25.4) if spec_ else float(DPI)
    report['source_dpi']=round(float(eff_dpi))
    if eff_dpi<LOW_DPI:
        need=int(ceil(image.height*LOW_DPI/eff_dpi/100)*100) if eff_dpi>0 else 0
        report['warnings']=[w for w in report['warnings'] if w['code']!='low_face_resolution']
        _add_warning(report,'low_resolution',f"This photo has about {eff_dpi:.0f} pixels per inch at print size, so it may print soft. For a sharp {spec_.name} print, use a photo at least {need} pixels tall (any recent phone camera is enough).")
    image=image.crop(box).resize((width,height),Image.Resampling.LANCZOS)  # out-of-source rows have alpha 0
    if up>1.5:   # restore some edge crispness lost to enlargement; mild, no halos
        from PIL import ImageFilter
        image=image.filter(ImageFilter.UnsharpMask(radius=min(3.,.8*up),percent=35,threshold=3))
    alpha=foreground.getchannel('A').crop(box).resize((width,height),Image.Resampling.LANCZOS) if background=='solid' and foreground is not None else None
    if auto_retouch and face is not None:
        fx,fy,fw,fh=face
        sx,sy=width/(box[2]-box[0]),height/(box[3]-box[1])
        mapped_face=((fx*load_width+pad_x-box[0])*sx,(fy*load_height-box[1])*sy,fw*load_width*sx,fh*load_height*sy)
        if natural_retouch and geometry is not None:
            # Studio glare pass already ran at source resolution; add final-size detail.
            import numpy as np
            mapped=(np.asarray(geometry['points'])+np.array([pad_x,0])-np.array([box[0],box[1]]))*np.array([sx,sy])
            image=_hair_tone(image,alpha,mapped)
            image=_hair_tips(image,alpha,mapped)
            image=_hair_curls(image,alpha,mapped,strands)
            image=_hair_depth(image,alpha,mapped)
            image=_studio_finish(image,mapped_face,alpha)
        else:
            image=_tune_face(image,mapped_face,natural_retouch=natural_retouch,alpha=alpha)
    if cutout and foreground is not None:
        image=_clean_edges(image,alpha)
    elif background=='solid' and foreground is not None:
        image=_composite_on_background(image,alpha,_rgb(bg_color))
    report['can_export']=not any(warning['severity']=='error' for warning in report['warnings'])
    image = ImageEnhance.Brightness(image).enhance(brightness)
    image = ImageEnhance.Contrast(image).enhance(contrast)
    image = ImageEnhance.Sharpness(image).enhance(sharpness)
    if cutout and foreground is not None:
        image=image.convert('RGB');image.putalpha(alpha)
    return image


def on_background(image: Image.Image, colour: str) -> Image.Image:
    """Put a colour behind a transparent cut-out; other photos pass through."""
    if image.mode!='RGBA':return image
    return Image.alpha_composite(Image.new('RGBA',image.size,(*_rgb(colour),255)),image).convert('RGB')


def sheet_positions(photo: Image.Image, *, spacing_mm: float = 0.0,
               margin_mm: float = 0.0, copies: int | None = None) -> list[tuple[int, int]]:
    """Exact-size copies, up to eight, on a landscape 6 × 4 inch sheet."""
    if not 0 <= spacing_mm <= 10 or not 0 <= margin_mm <= 15:
        raise ValueError("Invalid margin or spacing")
    pw, ph = photo.size
    allowed_copies = ((2,) if photo.size == photo_pixels(PRESETS["us-2x2"])
                      else (4, 6, 8) if photo.size == photo_pixels(PRESETS["35x45"])
                      else tuple(range(1, 9)))
    gap = round(spacing_mm / 25.4 * DPI)
    margin = round(max(2.0, margin_mm) / 25.4 * DPI)
    cols = floor((PAPER_W - 2*margin + gap) / (pw+gap))
    rows = floor((PAPER_H - 2*margin + gap) / (ph+gap))
    capacity = min(8, max(0, cols) * max(0, rows))
    if copies is None:
        # Default: the most copies the sheet holds (6 for open choices), never over capacity.
        copies = allowed_copies[0] if len(allowed_copies) < 8 else max(1, min(6, capacity))
    if isinstance(copies, bool) or not isinstance(copies, int) or copies not in allowed_copies:
        choices = ", ".join(map(str, allowed_copies))
        raise ValueError(f"Choose {choices} copies for this photo size")
    if copies > capacity:
        raise ValueError(f"This photo size fits at most {capacity} copies on a landscape 4 × 6 sheet. Choose fewer copies or a smaller photo size.")
    positions = []
    # Prefer balanced rows: four copies use a 2 × 2 grid whenever it fits.
    preferred_cols = 2 if copies in (2, 3, 4) else (copies + 1) // 2
    candidates = [c for c in range(1, min(cols, copies) + 1)
                  if (copies + c - 1) // c <= rows]
    used_cols = min(candidates, key=lambda c: (abs(c - preferred_cols), c))
    used_rows = (copies + used_cols - 1) // used_cols
    # Use spare paper for cutting gutters while preserving every photo pixel.
    desired_gap = max(gap, round(4 / 25.4 * DPI))
    gap_x = min(desired_gap, (PAPER_W - 2*margin - used_cols*pw) // (used_cols-1)) if used_cols > 1 else 0
    gap_y = min(desired_gap, (PAPER_H - 2*margin - used_rows*ph) // (used_rows-1)) if used_rows > 1 else 0
    first_y = (PAPER_H - (used_rows*ph + (used_rows-1)*gap_y)) // 2
    for row in range(used_rows):
        row_count = min(used_cols, copies - row * used_cols)
        first_x = (PAPER_W - (row_count*pw + (row_count-1)*gap_x)) // 2
        for col in range(row_count):
            positions.append((first_x+col*(pw+gap_x), first_y+row*(ph+gap_y)))
    return positions


def make_sheet(photo: Image.Image, *, spacing_mm: float = 0.0,
               margin_mm: float = 0.0, copies: int | None = None) -> tuple[Image.Image, int]:
    positions = sheet_positions(photo, spacing_mm=spacing_mm, margin_mm=margin_mm, copies=copies)
    sheet = Image.new("RGB", (PAPER_W, PAPER_H), "white")
    for position in positions:
        sheet.paste(photo.convert("RGB"), position)
    _draw_cut_marks(sheet, positions, photo.size)
    return sheet, len(positions)


def _draw_cut_marks(sheet: Image.Image, positions, size) -> None:
    """Thin grey corner marks outside each photo, so white backgrounds can be cut
    exactly. Marks stay in the gutters and margins and never touch a photo."""
    from PIL import ImageDraw
    pw, ph = size
    mm = DPI / 25.4
    off, length, width = round(.5*mm), round(2*mm), max(1, round(.1*mm))
    rects = [(x, y, x+pw, y+ph) for x, y in positions]
    draw = ImageDraw.Draw(sheet)

    def clear(x0, y0, x1, y1):
        x0, x1 = sorted((x0, x1)); y0, y1 = sorted((y0, y1))
        return (x0 >= 0 and y0 >= 0 and x1 < sheet.width and y1 < sheet.height and
                not any(x0 <= r[2] and x1 >= r[0]-1 and y0 <= r[3] and y1 >= r[1]-1 for r in rects))

    for x0, y0, x1, y1 in rects:
        for cx, sx in ((x0, -1), (x1-1, 1)):
            for cy, sy in ((y0, -1), (y1-1, 1)):
                # Horizontal mark continuing the top/bottom edge; vertical one continuing the side.
                h = (cx+sx*off, cy, cx+sx*(off+length), cy)
                v = (cx, cy+sy*off, cx, cy+sy*(off+length))
                for line in (h, v):
                    if clear(*line):
                        draw.line(line, fill=(150, 150, 150), width=width)


def image_bytes(image: Image.Image, kind: Literal["png", "jpg"] = "png") -> bytes:
    output = BytesIO()
    if kind == "png":
        image.save(output, format="PNG", dpi=(DPI, DPI))
    else:
        image.convert("RGB").save(output, format="JPEG", quality=95, subsampling=0, dpi=(DPI, DPI))
    return output.getvalue()


def word_bytes(photo: Image.Image, *, spacing_mm: float = 0.0,
               margin_mm: float = 0.0, copies: int | None = None) -> bytes:
    """Independent floating pictures, positioned using the shared print layout."""
    positions = sheet_positions(photo, spacing_mm=spacing_mm, margin_mm=margin_mm, copies=copies)
    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width = Inches(6)
    section.page_height = Inches(4)
    section.left_margin = section.right_margin = Inches(0)
    section.top_margin = section.bottom_margin = Inches(0)
    section.header_distance = section.footer_distance = Inches(0)
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = Pt(1)
    photo_data = image_bytes(photo)
    for index, (x, y) in enumerate(positions, start=1):
        shape = p.add_run().add_picture(BytesIO(photo_data),
                    width=Inches(photo.width / DPI), height=Inches(photo.height / DPI))
        inline = shape._inline
        # A page-relative floating picture can be dragged without reflowing its neighbours.
        anchor = OxmlElement("wp:anchor")
        for key, value in {"distT":"0", "distB":"0", "distL":"0", "distR":"0",
                           "simplePos":"0", "relativeHeight":str(index), "behindDoc":"0",
                           "locked":"0", "layoutInCell":"1", "allowOverlap":"1"}.items():
            anchor.set(key, value)
        simple = OxmlElement("wp:simplePos")
        simple.set("x", "0"); simple.set("y", "0")
        anchor.append(simple)
        for axis, value in (("H", x), ("V", y)):
            position = OxmlElement(f"wp:position{axis}")
            position.set("relativeFrom", "page")
            offset = OxmlElement("wp:posOffset")
            offset.text = str(round(value / DPI * 914400))
            position.append(offset)
            anchor.append(position)
        anchor.append(inline.find(qn("wp:extent")))
        effect = OxmlElement("wp:effectExtent")
        for side in ("l", "t", "r", "b"):
            effect.set(side, "0")
        anchor.append(effect)
        anchor.append(OxmlElement("wp:wrapNone"))
        properties = inline.find(qn("wp:docPr"))
        properties.set("name", f"Passport photo {index}")
        properties.set("descr", f"Individually editable passport photo {index}")
        anchor.append(properties)
        frame_properties = inline.find(qn("wp:cNvGraphicFramePr"))
        if frame_properties is not None:
            anchor.append(frame_properties)
        anchor.append(inline.find(qn("a:graphic")))
        inline.getparent().replace(inline, anchor)
    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def pdf_bytes(sheet: Image.Image) -> bytes:
    from reportlab.lib.utils import ImageReader
    out = BytesIO()
    pdf = canvas.Canvas(out, pagesize=(6*72, 4*72), pageCompression=1)
    pdf.drawImage(ImageReader(sheet), 0, 0, width=6*72, height=4*72)
    pdf.showPage()
    pdf.save()
    return out.getvalue()


# As long as an upload is kept (main.py), so later changes never redo the cut-out.
_CACHE_TTL=30*60
SEGMENT_CACHE_ITEMS=12
SEGMENT_CACHE_BYTES=24*1024*1024
_CACHE_LOCK=RLock()      # only for quick cache reads and writes, never while rendering
# One cut-out and one plain render may run at once; more of either wait their turn,
# so a small server's memory cannot be exhausted, and a quick size change never
# waits behind a slow cut-out.
_CUTOUT_LOCK=RLock()
_PLAIN_LOCK=RLock()
_PHOTO_CACHE=OrderedDict()
_SEGMENT_CACHE=OrderedDict()
_CACHE_TIMERS={}


def _cache_get(cache,key):
    entry=cache.get(key)
    if entry is None:return None
    expires,data,report=entry
    if expires<=monotonic():
        _cache_drop(cache,key)
        return None
    cache.move_to_end(key)
    return data,deepcopy(report)


def _cache_drop(cache,key):
    cache.pop(key,None)
    timer=_CACHE_TIMERS.pop((id(cache),key),None)
    if timer is not None:timer.cancel()


def _cache_put(cache,key,data,report,limit,max_bytes):
    if len(data)>max_bytes:return
    _cache_drop(cache,key)
    expires=monotonic()+_CACHE_TTL
    cache[key]=(expires,data,deepcopy(report))
    cache.move_to_end(key)
    while len(cache)>limit or sum(len(item[1]) for item in cache.values())>max_bytes:
        _cache_drop(cache,next(iter(cache)))
    def expire():
        with _CACHE_LOCK:
            if key in cache and cache[key][0]==expires:_cache_drop(cache,key)
    timer=Timer(_CACHE_TTL,expire)
    timer.daemon=True
    _CACHE_TIMERS[(id(cache),key)]=timer
    timer.start()


def clear_processing_cache():
    with _CACHE_LOCK:
        for timer in _CACHE_TIMERS.values():timer.cancel()
        _CACHE_TIMERS.clear()
        _PHOTO_CACHE.clear()
        _SEGMENT_CACHE.clear()


def _cached_foreground(image, hair_limit: float | None = None, tilt=None):
    key=sha256(image.tobytes()).hexdigest()+str(image.size)+str(None if hair_limit is None else round(hair_limit))
    with _CUTOUT_LOCK:
        with _CACHE_LOCK:cached=_cache_get(_SEGMENT_CACHE,key)
        if cached is None:
            foreground=_remove_background(image,hair_limit,tilt)
            # Invalid masks are never cached as successful replacements.
            _validate_foreground(foreground,image.size,{})
            output=BytesIO();foreground.getchannel('A').save(output,format='PNG',compress_level=1)
            alpha_bytes=output.getvalue()
            with _CACHE_LOCK:_cache_put(_SEGMENT_CACHE,key,alpha_bytes,{},SEGMENT_CACHE_ITEMS,SEGMENT_CACHE_BYTES)
        else:
            alpha_bytes,_=cached
    result=image.convert('RGBA')
    result.putalpha(Image.open(BytesIO(alpha_bytes)).copy())
    return result


def _photo_key(raw: bytes, options: dict) -> str:
    # Layout-only values (copies, margins, export format) never enter this key.
    return sha256(raw+json.dumps(options,sort_keys=True,allow_nan=False).encode()).hexdigest()


def needs_cutout(options: dict) -> bool:
    return options.get('background','original')!='original' or bool(options.get('refine_framing'))


def cached_photo(raw: bytes, **options):
    """An already processed photo and its report, or None. Never waits for a render."""
    with _CACHE_LOCK:cached=_cache_get(_PHOTO_CACHE,_photo_key(raw,options))
    if cached is None:return None
    data,report=cached
    image=Image.open(BytesIO(data))
    return image.convert('RGBA' if image.mode=='RGBA' else 'RGB'),report


def cached_render_photo(raw: bytes,**options):
    with _CUTOUT_LOCK if needs_cutout(options) else _PLAIN_LOCK:
        cached=cached_photo(raw,**options)
        if cached is not None:return cached
        report={}
        photo=render_photo(raw,diagnostics=report,**options)
        output=BytesIO();photo.save(output,format='PNG',compress_level=1)
        with _CACHE_LOCK:_cache_put(_PHOTO_CACHE,_photo_key(raw,options),output.getvalue(),report,8,48*1024*1024)
        return photo.copy(),deepcopy(report)


def at_uploaded_size(raw: bytes, image: Image.Image) -> Image.Image:
    """Bring an Original-size result back to the uploaded photo's own pixel size.

    Large photos are processed at WORK_MAX_SIDE. The result is enlarged and the
    fine detail that shrinking removed is added back from the upload itself.
    """
    import cv2
    import numpy as np
    with _PLAIN_LOCK:   # large photos need memory: one at a time
        full=load_photo(raw,full_size=True)
        if full.size==image.size:return image
        size=full.size
        source=np.asarray(full);del full
        soft=cv2.resize(np.asarray(load_photo(raw)),size,interpolation=cv2.INTER_CUBIC)
        out=cv2.resize(np.asarray(image),size,interpolation=cv2.INTER_CUBIC)
        for y in range(0,size[1],256):   # in strips, to keep memory low
            rows=slice(y,y+256)
            detail=source[rows].astype(np.int16)-soft[rows]
            if out.shape[2]==4:   # never bring back old background at a cut-out's edge
                detail[out[rows,:,3]<255]=0
            out[rows,:,:3]=np.clip(out[rows,:,:3]+detail,0,255)
        return Image.fromarray(out)


PREVIEW_MAX_SIDE=1200

def preview_bytes(image: Image.Image) -> bytes:
    """A small, quick-to-download copy for the screen; downloads stay full quality."""
    small=image.copy();small.thumbnail((PREVIEW_MAX_SIDE,PREVIEW_MAX_SIDE),Image.Resampling.LANCZOS)
    output=BytesIO();small.save(output,format='WEBP',quality=88,method=2)
    return output.getvalue()
