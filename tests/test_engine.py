import io
import os
import sys
import unittest
import os as _os
_os.environ.setdefault('PASSPORT_DPI', '300')  # legacy pixel assertions; 600 DPI is tested separately
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend'))
from unittest.mock import patch
from PIL import Image, ImageDraw
from docx import Document
from engine import PRESETS, load_photo, render_photo, photo_pixels, make_sheet, image_bytes, word_bytes, pdf_bytes

class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        im=Image.new('RGB',(850,1100),(150,180,200));out=io.BytesIO();im.save(out,format='JPEG');cls.raw=out.getvalue()
    def test_presets(self):
        self.assertEqual(photo_pixels(PRESETS['us-2x2']),(600,600))
        self.assertEqual(photo_pixels(PRESETS['35x45']),(413,531))
    def test_input_validation(self):
        with self.assertRaises(ValueError):load_photo(b'not an image')
        with self.assertRaises(ValueError):load_photo(b'x'*(15*1024*1024+1))
        with self.assertRaises(ValueError):render_photo(self.raw,preset='missing')
    def test_resize_and_exports(self):
        photo=render_photo(self.raw,preset='35x45',face_centered=False)
        self.assertEqual(photo.size,(413,531))
        png=image_bytes(photo);self.assertEqual(Image.open(io.BytesIO(png)).size,photo.size)
        sheet,count=make_sheet(photo)
        self.assertEqual(sheet.size,(1800,1200))
        self.assertEqual(count,4)
        doc=Document(io.BytesIO(word_bytes(photo)))
        self.assertAlmostEqual(doc.sections[0].page_width.inches,6,places=2)
        self.assertAlmostEqual(doc.sections[0].page_height.inches,4,places=2)
        self.assertEqual(len(doc.inline_shapes),0)
        self.assertEqual(len(doc.element.xpath("//wp:anchor")),4)
        self.assertTrue(pdf_bytes(sheet).startswith(b'%PDF'))
    def test_word_has_independent_movable_photos(self):
        from engine import sheet_positions
        from docx.oxml.ns import qn
        for preset, counts in (("us-2x2", (2,)), ("35x45", (4,6,8))):
            photo=Image.new('RGB',photo_pixels(PRESETS[preset]),'black')
            for copies in counts:
                doc=Document(io.BytesIO(word_bytes(photo,copies=copies)))
                anchors=doc.element.xpath('//wp:anchor')
                self.assertEqual(len(anchors),copies)
                self.assertEqual(len(doc.element.xpath('//wp:inline')),0)
                self.assertEqual(len({a.find(qn('wp:docPr')).get('id') for a in anchors}),copies)
                for anchor,(x,y) in zip(anchors,sheet_positions(photo,copies=copies)):
                    self.assertEqual(anchor.get('locked'),'0')
                    for axis,coordinate in (('H',x),('V',y)):
                        pos=anchor.find(qn('wp:position'+axis))
                        self.assertEqual(pos.get('relativeFrom'),'page')
                        self.assertEqual(int(pos.find(qn('wp:posOffset')).text),round(coordinate/300*914400))
                    extent=anchor.find(qn('wp:extent'))
                    self.assertEqual(int(extent.get('cx')),round(photo.width/300*914400))
                    self.assertEqual(int(extent.get('cy')),round(photo.height/300*914400))
                    blip=anchor.find('.//'+qn('a:blip'))
                    embedded=doc.part.related_parts[blip.get(qn('r:embed'))].blob
                    self.assertEqual(Image.open(io.BytesIO(embedded)).size,photo.size)

    def test_no_downscale_for_paper(self):
        photo=render_photo(self.raw,preset='us-2x2',face_centered=False)
        sheet,count=make_sheet(photo)
        self.assertEqual(count,2)
        self.assertEqual(sheet.size,(1800,1200))
    def test_selected_copy_counts(self):
        photo = Image.new('RGB', (300,300), 'black')
        for copies in range(1,9):
            sheet,count = make_sheet(photo,copies=copies)
            self.assertEqual(count,copies)
            self.assertEqual(sum(1 for pixel in sheet.getdata() if pixel == (0,0,0)), copies*300*300)
        for copies in (0,9,1.5):
            with self.assertRaises(ValueError):make_sheet(photo,copies=copies)
        with self.assertRaises(ValueError):make_sheet(Image.new('RGB',(600,600)),copies=7)

    def test_four_copies_have_two_rows_and_cutting_gutters(self):
        photo = Image.new('RGB', (413, 531), 'black')
        sheet, count = make_sheet(photo, copies=4)
        self.assertEqual(count, 4)
        # Connected components measure actual printed rectangles and their gutters.
        import cv2
        import numpy as np
        mask = (np.asarray(sheet)[:, :, 0] == 0).astype('uint8')
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        boxes = sorted([tuple(map(int, box[:4])) for box in stats[1:]], key=lambda box: (box[1], box[0]))
        self.assertEqual(len(boxes), 4)
        self.assertEqual([box[2:] for box in boxes], [(413, 531)] * 4)
        self.assertEqual(boxes[0][1], boxes[1][1])
        self.assertEqual(boxes[2][1], boxes[3][1])
        self.assertGreaterEqual(boxes[1][0] - boxes[0][0] - 413, 35)
        self.assertGreaterEqual(boxes[2][1] - boxes[0][1] - 531, 35)

    def test_passport_copy_rules(self):
        large = Image.new('RGB', (600,600), 'black')
        standard = Image.new('RGB', (413,531), 'black')
        self.assertEqual(make_sheet(large)[1], 2)
        self.assertEqual(make_sheet(standard)[1], 4)
        for copies in (1,3,4,6,8):
            with self.assertRaises(ValueError):make_sheet(large,copies=copies)
        for copies in (1,2,3,5,7):
            with self.assertRaises(ValueError):make_sheet(standard,copies=copies)
        import cv2
        import numpy as np
        for photo, counts in ((large, (2,)), (standard, (4,6,8))):
            for copies in counts:
                sheet, count = make_sheet(photo,copies=copies)
                mask=(np.asarray(sheet)[:,:,0]==0).astype('uint8')
                _,_,stats,_=cv2.connectedComponentsWithStats(mask)
                self.assertEqual(len(stats)-1, copies)
                self.assertTrue(all(tuple(box[2:4]) == photo.size for box in stats[1:]))
                self.assertTrue(all(box[0]>=24 and box[1]>=24 and box[0]+box[2]<=1776 and box[1]+box[3]<=1176 for box in stats[1:]))

    def test_head_preserved_in_square_crop(self):
        portrait = Image.new('RGB', (800,1200), 'white')
        ImageDraw.Draw(portrait).rectangle((280,60,520,210), fill='red')
        raw=io.BytesIO();portrait.save(raw,format='PNG')
        with patch('engine._face_box',return_value=(.35,.2,.3,.25)):
            photo=render_photo(raw.getvalue(),preset='us-2x2',auto_retouch=False)
        reds=[(i%600,i//600) for i,p in enumerate(photo.getdata()) if p[0]>200 and p[1]<40]
        self.assertTrue(reds)
        self.assertGreater(min(y for x,y in reds),0)
        self.assertLess(max(y for x,y in reds),599)

    def test_no_detection_preserves_top(self):
        portrait=Image.new('RGB',(800,1200),'white')
        ImageDraw.Draw(portrait).rectangle((300,0,500,100),fill='red')
        raw=io.BytesIO();portrait.save(raw,format='PNG')
        with patch('engine._face_box',return_value=None):
            photo=render_photo(raw.getvalue(),preset='us-2x2',auto_retouch=False)
        self.assertTrue(any(r>200 and g<40 for r,g,b in photo.getdata()))

    def test_smart_crop_stays_in_source_and_preserves_head(self):
        from engine import _smart_crop_box
        for size, face in (((800,1200),(.35,.2,.3,.25)),
                           ((1200,800),(.05,.2,.2,.3)),
                           ((800,1200),(.65,.12,.3,.2))):
            image=Image.new('RGB',size)
            for preset in PRESETS.values():
                for offset in (-1,0,1):
                    box=_smart_crop_box(image,photo_pixels(preset),face,offset_x=offset,offset_y=offset)
                    self.assertGreaterEqual(box[0],0)
                    self.assertGreaterEqual(box[1],0)
                    self.assertLessEqual(box[2],size[0])
                    self.assertLessEqual(box[3],size[1])
                    fx,fy,fw,fh=face
                    self.assertLessEqual(box[0],round(max(0,fx-.25*fw)*size[0]))
                    self.assertLessEqual(box[1],round(max(0,fy-.6*fh)*size[1]))
                    self.assertGreaterEqual(box[2],round(min(1,fx+1.25*fw)*size[0]))
                    self.assertGreaterEqual(box[3],round(min(1,fy+1.1*fh)*size[1]))

    def test_smart_crop_does_not_add_padding(self):
        import numpy as np
        from engine import _smart_crop_box
        image=Image.new('RGB',(800,1200),'#884422')
        ImageDraw.Draw(image).rectangle((0,0,20,20),fill='blue')
        raw=io.BytesIO();image.save(raw,format='PNG')
        with patch('engine._face_box',return_value=None):
            actual=render_photo(raw.getvalue(),preset='us-2x2',auto_retouch=False)
        expected=image.crop((0,0,800,800)).resize((600,600),Image.Resampling.LANCZOS)
        self.assertTrue(np.array_equal(np.asarray(actual),np.asarray(expected)))
        with self.assertRaisesRegex(ValueError,'too tightly framed'):
            _smart_crop_box(Image.new('RGB',(300,1200)),(600,600),(.1,.2,.8,.5))

    def test_facial_tuning_is_bounded_and_keeps_geometry(self):
        import numpy as np
        from engine import _tune_face
        image=Image.new('RGB',(600,600),(38,29,21))
        ImageDraw.Draw(image).rectangle((255,230,345,245),fill=(60,48,35))
        original=np.asarray(image,dtype=float)
        tuned=np.asarray(_tune_face(image,(180,150,240,300)),dtype=float)
        self.assertEqual(tuned.shape,original.shape)
        self.assertTrue(np.array_equal(tuned[0:40],original[0:40]))
        self.assertGreater(tuned[300,300,0],original[300,300,0])
        self.assertLessEqual(abs(tuned-original).max(),16)
        # The existing facial detail stays in the same location.
        feature_level = (np.median(tuned[233:243,260:340,0])+np.median(tuned[300:350,250:350,0]))/2
        ys,xs = np.where(tuned[:,:,0]>feature_level)
        self.assertLessEqual(abs(xs.min()-255),1)
        self.assertLessEqual(abs(xs.max()-345),1)
        self.assertLessEqual(abs(ys.min()-230),1)
        self.assertLessEqual(abs(ys.max()-245),1)
        self.assertIs(_tune_face(image,None),image)

    def test_numpy_face_detection_coordinates(self):
        import numpy as np
        from engine import _smart_crop_box
        face = (.35, .2, .3, .25)
        image = Image.new('RGB', (800,1200), (70,55,40))
        raw = io.BytesIO(); image.save(raw, format='PNG')
        expected_box = _smart_crop_box(image, (413,531), face)
        for dtype in (np.float32, np.float64):
            coordinates = np.array(face, dtype=dtype)
            self.assertEqual(_smart_crop_box(image, (413,531), coordinates), expected_box)
            for detected in (coordinates, tuple(coordinates)):
                with patch('engine._face_box', return_value=detected):
                    result = render_photo(raw.getvalue())
                self.assertEqual(result.size, (413,531))
                self.assertGreater(result.getpixel((206,265))[0], 70)

    def test_eye_line_straightening_rotates_without_border_fill(self):
        from engine import _straighten_portrait
        import numpy as np
        from math import radians, sin, cos, atan2, degrees
        source=Image.new('RGB',(800,1000),'#abbccc')
        draw=ImageDraw.Draw(source)
        draw.ellipse((300,380,320,400),fill='red')
        draw.ellipse((480,410,500,430),fill='red')
        angle=degrees(atan2(30,180))
        with patch('engine._eye_line_angle',return_value=angle):
            result,face=_straighten_portrait(source,(.3,.35,.4,.25))
        self.assertLess(result.width,source.width)
        # Rotation corners are discarded, rather than painted into the photo.
        self.assertTrue(all(sum(result.getpixel(point))>0 for point in ((0,0),(result.width-1,0),(0,result.height-1),(result.width-1,result.height-1))))
        pixels=np.asarray(result)
        ys,xs=np.where((pixels[:,:,0]>200)&(pixels[:,:,1]<60))
        middle=(xs.min()+xs.max())/2
        self.assertLess(abs(ys[xs<middle].mean()-ys[xs>middle].mean()),2)
        with patch('engine._eye_line_angle',return_value=None):
            unchanged,_=_straighten_portrait(source,(.3,.35,.4,.25))
        self.assertIs(unchanged,source)

    def test_segmented_hair_improves_headroom(self):
        from engine import _subject_head_top, _smart_crop_box
        foreground=Image.new('RGBA',(800,1200),(0,0,0,0))
        ImageDraw.Draw(foreground).ellipse((250,210,550,600),fill=(90,70,50,255))
        face=(.35,.25,.3,.25)
        top=_subject_head_top(foreground,face)
        self.assertIsNotNone(top)
        self.assertGreaterEqual(top,200)
        image=Image.new('RGB',foreground.size)
        conservative=_smart_crop_box(image,(413,531),face)
        tighter=_smart_crop_box(image,(413,531),face,head_top_hint=top)
        self.assertLess(tighter[3]-tighter[1],conservative[3]-conservative[1])
        self.assertLess(tighter[1],top)
        self.assertIsNone(_subject_head_top(Image.new('RGBA',foreground.size),face))

    def test_reference_style_crop_proportions(self):
        from engine import _smart_crop_box
        image=Image.new('RGB',(1200,1600))
        face=(.3125,.28,.375,.28)  # realistic, roughly square Haar box
        top=170
        box=_smart_crop_box(image,(413,531),face,head_top_hint=top)
        crop_height=box[3]-box[1]
        chin=(face[1]+1.1*face[3])*1600
        self.assertAlmostEqual((top-box[1])/crop_height,.075,delta=.003)
        # ICAO 35x45: chin-to-crown 32-36 mm of 45 mm.
        self.assertAlmostEqual((chin-top)/crop_height,.755,delta=.003)
        self.assertAlmostEqual(((face[0]+face[2]/2)*1200-box[0])/(box[2]-box[0]),.5,delta=.002)

    def test_background_mode_does_not_change_crop(self):
        import numpy as np
        source=Image.new('RGB',(1200,1600),'#aabbcc')
        mask=Image.new('RGBA',source.size,(0,0,0,0))
        ImageDraw.Draw(source).ellipse((310,170,890,980),fill=(100,70,50))
        ImageDraw.Draw(mask).ellipse((310,170,890,980),fill=(100,70,50,255))
        raw=io.BytesIO();source.save(raw,format='PNG')
        with patch('engine._face_box',return_value=(.25,.28,.5,.3)), patch('engine._eye_line_angle',return_value=None), patch('engine._remove_background',return_value=mask):
            original=render_photo(raw.getvalue(),background='original',auto_retouch=False)
            solid=render_photo(raw.getvalue(),background='solid',auto_retouch=False)
        for photo in (original,solid):
            rgb=np.asarray(photo)
            ys,xs=np.where((rgb[:,:,0]==100)&(rgb[:,:,1]==70)&(rgb[:,:,2]==50))
            bounds=(xs.min(),ys.min(),xs.max(),ys.max())
            if photo is original:expected=bounds
            else:
                # Compositing resampled alpha can change the last solid edge pixel.
                self.assertTrue(all(abs(a-b)<=3 for a,b in zip(bounds,expected)))

    def test_every_preset_meets_its_composition_standard(self):
        from engine import _smart_crop_box,_framing_report,PRESETS,photo_pixels
        image=Image.new('RGB',(2400,3200))
        face=(.38,.3,.24,.18)
        for key,preset in PRESETS.items():
            for hair_top in (None,.3*3200-.55*.18*3200):
                box=_smart_crop_box(image,photo_pixels(preset),face,head_top_hint=hair_top)
                report=_framing_report(box,face,hair_top,image.size,preset)
                self.assertTrue(report['head_ok'],(key,report))
                self.assertTrue(report['eyes_ok'],(key,report))
                self.assertAlmostEqual((box[2]-box[0])/(box[3]-box[1]),preset.width_mm/preset.height_mm,delta=.01)

    def test_replacement_background_may_pad_above_a_tight_source(self):
        from engine import _smart_crop_box
        image=Image.new('RGB',(1200,1400))
        face=(.3,.12,.4,.3)   # hair touches the top of the source
        plain=_smart_crop_box(image,(413,531),face,head_top_hint=10)
        padded=_smart_crop_box(image,(413,531),face,head_top_hint=10,allow_top_pad=True)
        self.assertGreaterEqual(plain[1],0)
        self.assertLess(padded[1],0)
        self.assertLessEqual(padded[3],1400)

    def test_square_has_its_own_crop_proportions(self):
        from engine import _smart_crop_box
        image=Image.new('RGB',(1800,1800))
        face=(.35,.3,.3,.3)
        hair_top=300
        square=_smart_crop_box(image,(600,600),face,head_top_hint=hair_top)
        portrait=_smart_crop_box(image,(413,531),face,head_top_hint=hair_top)
        height=square[3]-square[1]
        chin=(face[1]+1.1*face[3])*1800
        self.assertEqual(square[2]-square[0],height)
        self.assertAlmostEqual((hair_top-square[1])/height,.08,delta=.003)
        self.assertAlmostEqual((chin-hair_top)/height,.60,delta=.003)
        self.assertGreater(height,portrait[3]-portrait[1])

    def test_flat_face_gets_contrast_without_washing_out(self):
        import numpy as np
        from engine import _tune_face
        yy,xx=np.indices((600,600))
        luminance=(105+12*np.sin(xx/15)+7*np.cos(yy/23)).astype('uint8')
        image=Image.fromarray(np.repeat(luminance[:,:,None],3,axis=2))
        tuned=np.asarray(_tune_face(image,(160,130,280,340),natural_retouch=True).convert('L'))
        region=np.s_[200:400,220:380]
        before=luminance[region].astype(float)
        after=tuned[region].astype(float)
        self.assertGreater(after.std(),before.std()*1.12)
        self.assertLess(abs(float(np.median(after))-float(np.median(before))),5)
        self.assertTrue(np.array_equal(tuned[:30],luminance[:30]))

    def test_near_upright_photo_preserves_original_orientation(self):
        from engine import _straighten_portrait
        source=Image.new('RGB',(800,1000),'white')
        ImageDraw.Draw(source).rectangle((250,200,550,700),fill='black')
        face=(.3,.35,.4,.25)
        for angle in (-2.9,-2.02,-1.,0.,1.,2.9,None):
            with patch('engine._eye_line_angle',return_value=angle):
                result,result_face=_straighten_portrait(source,face)
            self.assertIs(result,source)
            self.assertEqual(result_face,face)

    def test_generic_skin_retouch_across_tones_and_sizes(self):
        import numpy as np
        from engine import _retouch_skin
        for size in (320,600):
            for skin in ((85,55,40),(155,105,80),(220,175,150)):
                image=Image.new('RGB',(size,size),(30,90,150))
                x,y,w,h=size*.2,size*.2,size*.6,size*.65
                draw=ImageDraw.Draw(image)
                draw.ellipse((x,y-h*.12,x+w,y+h),fill=skin)
                spot=(round(x+w*.23),round(y+h*.6))
                dark=tuple(max(0,c-25) for c in skin)
                draw.ellipse((spot[0]-1,spot[1]-1,spot[0]+1,spot[1]+1),fill=dark)
                eye=(round(x+w*.3),round(y+h*.32))
                mouth=(round(x+w*.5),round(y+h*.85))
                draw.ellipse((eye[0]-4,eye[1]-2,eye[0]+4,eye[1]+2),fill=(20,15,12))
                draw.ellipse((mouth[0]-8,mouth[1]-3,mouth[0]+8,mouth[1]+3),fill=(65,25,25))
                before=np.asarray(image).copy()
                after=np.asarray(_retouch_skin(image,(x,y,w,h)))
                self.assertEqual(after.shape,before.shape)
                self.assertTrue(np.array_equal(after[spot[1],spot[0]],before[spot[1],spot[0]]))
                self.assertTrue(np.array_equal(after[eye[1]-2:eye[1]+3,eye[0]-4:eye[0]+5],before[eye[1]-2:eye[1]+3,eye[0]-4:eye[0]+5]))
                self.assertTrue(np.array_equal(after[mouth[1]-3:mouth[1]+4,mouth[0]-8:mouth[0]+9],before[mouth[1]-3:mouth[1]+4,mouth[0]-8:mouth[0]+9]))
                self.assertTrue(np.array_equal(after[:20],before[:20]))

    def test_skin_colour_cleanup_reduces_local_blotches(self):
        import numpy as np
        import cv2
        from engine import _retouch_skin
        yy,xx=np.indices((500,500))
        skin=np.zeros((500,500,3),dtype='uint8');skin[:]=(150,105,80)
        # A small colour fluctuation in a cheek, without a change to head geometry.
        skin[310:335,180:210,0]+=12
        skin[310:335,180:210,2]-=7
        before=cv2.cvtColor(skin,cv2.COLOR_RGB2LAB).astype(float)
        after_rgb=np.asarray(_retouch_skin(Image.fromarray(skin),(100,100,300,350)))
        after=cv2.cvtColor(after_rgb,cv2.COLOR_RGB2LAB).astype(float)
        neutral=np.median(before[300:345,150:175,1:],axis=(0,1))
        patch=np.s_[310:335,180:210]
        self.assertLess(np.linalg.norm(after[patch][:,:,1:]-neutral,axis=2).mean(),np.linalg.norm(before[patch][:,:,1:]-neutral,axis=2).mean())

    def test_optional_tone_cleanup_preserves_texture_and_dark_marks(self):
        import numpy as np
        import cv2
        from engine import _retouch_skin
        yy,xx=np.indices((500,500))
        fine=1.5*np.sin(xx*1.6)+1.2*np.cos(yy*1.4)
        patch=14*np.exp(-((xx-180)**2+(yy-305)**2)/(2*11**2))
        for skin in ((85,55,40),(155,105,80),(220,175,150)):
            source=np.clip(np.array(skin)[None,None,:]+fine[:,:,None]-patch[:,:,None],0,255).astype('uint8')
            result=np.asarray(_retouch_skin(Image.fromarray(source),(100,100,300,350)))
            before=cv2.cvtColor(source,cv2.COLOR_RGB2LAB)[:,:,0].astype(float)
            after=cv2.cvtColor(result,cv2.COLOR_RGB2LAB)[:,:,0].astype(float)
            self.assertGreaterEqual(after[305,180],before[305,180]-2)
            # Fine texture remains in a clean forehead patch after cosmetic cleanup.
            region=np.s_[115:145,220:280]
            detail=after-cv2.GaussianBlur(after,(0,0),2)
            self.assertGreater(detail[region].std(),.5)
            self.assertTrue(np.array_equal(result[170:210,180:320],source[170:210,180:320]))

    def test_shoulders_level_without_moving_head_or_face(self):
        import numpy as np
        from engine import _shoulder_slope,_level_shoulders
        for slope in (-.14,.14):
            yy,xx=np.indices((1000,800))
            roof=610+slope*(xx-400)+np.abs(xx-400)*.12
            rgba=np.zeros((1000,800,4),dtype='uint8')
            body=(yy>=roof)&(xx>40)&(xx<760)
            rgba[body]=(80,110,140,255)
            image=Image.fromarray(rgba,'RGBA')
            draw=ImageDraw.Draw(image)
            draw.rectangle((365,430,435,650),fill=(140,95,70,255))
            draw.ellipse((280,100,520,500),fill=(140,95,70,255))
            draw.ellipse((320,300,340,315),fill=(20,15,10,255))
            face=(.35,.22,.3,.28)
            before=np.asarray(image).copy()
            measured,status=_shoulder_slope(image,face)
            self.assertEqual(status,'corrected')
            self.assertAlmostEqual(measured,slope,delta=.01)
            corrected,status=_level_shoulders(image,face)
            self.assertEqual(status,'corrected')
            self.assertEqual(corrected.size,image.size)
            self.assertTrue(np.array_equal(np.asarray(corrected)[100:500,280:521],before[100:500,280:521]))
            remaining,status=_shoulder_slope(corrected,face)
            self.assertIsNotNone(remaining)
            self.assertLess(abs(remaining),.035)

    def test_unverifiable_shoulders_are_not_warped(self):
        from engine import _level_shoulders
        image=Image.new('RGBA',(500,700),(80,100,120,255))
        output,status=_level_shoulders(image,(.3,.2,.4,.4))
        self.assertEqual(status,'unavailable')
        self.assertIs(output,image)

    def test_bad_params(self):
        with self.assertRaises(ValueError):render_photo(self.raw,zoom=10)
        with self.assertRaises(ValueError):make_sheet(Image.new('RGB',(1800,1200)),margin_mm=5)

if __name__=='__main__':unittest.main()


class CountryPresetTests(unittest.TestCase):
    def test_shared_pixel_sizes_use_the_rendered_preset(self):
        import engine
        engine._STYLE.value='strict'
        for key in ('uk','35x45','india','us-2x2'):
            engine._STYLE.key=key
            got=engine._preset_for_size(engine.photo_pixels(engine.PRESETS[key]))
            self.assertEqual(got.head_range,engine.PRESETS[key].head_range,key)
        engine._STYLE.key=None

    def test_country_presets_hold_official_head_sizes(self):
        import engine
        for key,(lo,hi) in {'uk':(29,34),'canada':(31,36),'india':(25,35),'china':(28,33)}.items():
            for style in ('strict','balanced'):
                p=engine._styled_preset(key,style)
                self.assertTrue(lo<=p.head_fraction*p.height_mm<=hi,(key,style))
