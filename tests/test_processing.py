"""R1 identity safeguards, failure handling and preview/export consistency."""
import asyncio
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
import os as _os
_os.environ.setdefault('PASSPORT_DPI', '300')  # legacy pixel assertions; 600 DPI is tested separately
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import numpy as np
from PIL import Image, ImageDraw
from fastapi import HTTPException, UploadFile
import engine as e
import main
import usage_log
usage_log.ENABLED=False  # tests never write the real usage database

FACE=(.3,.25,.4,.375)


def raw_image(size=(600,800), colour=(135,105,85), fmt='PNG'):
    photo=Image.new('RGB',size,colour)
    out=BytesIO();photo.save(out,format=fmt)
    return out.getvalue()


def foreground(size=(600,800)):
    photo=Image.new('RGBA',size,(0,0,0,0))
    ImageDraw.Draw(photo).ellipse((size[0]*.2,size[1]*.1,size[0]*.8,size[1]),fill=(135,105,85,255))
    return photo


class ProcessingSafetyTests(unittest.TestCase):
    def setUp(self):
        e.clear_processing_cache()

    def tearDown(self):
        e.clear_processing_cache()

    def test_document_default_keeps_permanent_marks_and_orientation(self):
        photo=Image.new('RGB',(600,800),(135,105,85))
        d=ImageDraw.Draw(photo)
        d.ellipse((225,395,233,403),fill=(25,20,18))
        d.line((260,320,280,350),fill=(180,150,125),width=3)
        raw=BytesIO();photo.save(raw,format='PNG')
        box=e._smart_crop_box(photo,(600,600),FACE)
        expected=photo.crop(box).resize((600,600),Image.Resampling.LANCZOS)
        with patch('engine._face_box',return_value=FACE), patch('engine._eye_line_angle',return_value=8), patch('engine._straighten_portrait',side_effect=AssertionError('default rotated')), patch('engine._level_shoulders',side_effect=AssertionError('default warped')), patch('engine._remove_background',side_effect=AssertionError('default segmented')):
            report={};actual=e.render_photo(raw.getvalue(),preset='us-2x2',diagnostics=report)
            untoned=e.render_photo(raw.getvalue(),preset='us-2x2',auto_retouch=False)
        self.assertTrue(np.array_equal(np.asarray(untoned),np.asarray(expected)))
        # Tone/detail now intentionally changes RGB values. The distinguishing
        # mark must retain its location and shape after the identical crop.
        before=np.asarray(expected.convert('L'))<60
        after=np.asarray(actual.convert('L'))<60
        self.assertGreater((before&after).sum()/max(1,(before|after).sum()),.90)
        for axis in (0,1):
            self.assertLess(abs(np.argwhere(before)[:,axis].mean()-np.argwhere(after)[:,axis].mean()),.5)
        self.assertIn('tilt_review',{item['code'] for item in report['warnings']})
        self.assertEqual(report['shoulders'],'not-adjusted')

    def test_finish_keeps_soft_alpha_boundary_pixels_unchanged(self):
        photo=Image.new('RGB',(300,400),(90,60,40))
        alpha=Image.new('L',photo.size,0)
        ImageDraw.Draw(alpha).rectangle((50,0,299,399),fill=255)
        ImageDraw.Draw(alpha).line((49,0,49,399),fill=128)
        before=np.asarray(photo);saved=np.asarray(alpha).copy()
        result=np.asarray(e._conservative_finish(photo,(60,70,180,250),alpha))
        self.assertTrue(np.array_equal(result[:,:52],before[:,:52]))
        self.assertTrue(np.array_equal(np.asarray(alpha),saved))
        self.assertGreater(float(result[150:250,100:200].mean()),float(before[150:250,100:200].mean()))

    def test_finish_reveals_existing_detail_without_moving_edges(self):
        from PIL import ImageFilter
        photo=Image.new('RGB',(320,400),(100,100,100))
        draw=ImageDraw.Draw(photo)
        draw.rectangle((160,0,319,399),fill=(150,150,150))
        photo=photo.filter(ImageFilter.GaussianBlur(.9))
        before=np.asarray(photo.convert('L'),dtype=float)
        after=np.asarray(e._conservative_finish(photo,(40,30,240,330)).convert('L'),dtype=float)
        old=np.diff(before[180,145:176]);new=np.diff(after[180,145:176])
        self.assertEqual(int(old.argmax()),int(new.argmax()))
        self.assertGreater(float(new.max()),float(old.max())*1.10)
        # The edge profile stays monotonic: no bright/dark ringing lobes.
        self.assertGreaterEqual(float(new.min()),0.)

    def test_finish_does_not_invent_texture_on_uniform_skin(self):
        photo=Image.new('RGB',(300,400),(100,65,45))
        result=np.asarray(e._conservative_finish(photo,(50,50,200,300)))
        centre=result[140:220,110:190].astype(float)
        self.assertLess(float(centre.std(axis=(0,1)).max()),.5)
        self.assertLess(abs(float(centre[:,:,0].mean()/centre[:,:,1].mean())-100/65),.03)

    def test_default_lifts_dark_face_without_changing_colour_ratios(self):
        photo=Image.new('RGB',(300,400),(70,45,30))
        ImageDraw.Draw(photo).ellipse((140,190,146,196),fill=(18,12,8))
        result=e._conservative_finish(photo,(60,70,180,250))
        before=np.asarray(photo,dtype=float);after=np.asarray(result,dtype=float)
        self.assertGreater(after[180,150,0],before[180,150,0]+5)
        self.assertLess(abs(after[180,150,0]/after[180,150,1]-70/45),.05)
        self.assertLess(after[193,143,0],30)
        self.assertTrue(np.array_equal(after[0,0],before[0,0]))

    def test_replacement_uses_mask_head_boundary_without_extra_toggle(self):
        with patch('engine._face_box',return_value=FACE), patch('engine._eye_line_angle',return_value=0), patch('engine._cached_foreground',return_value=foreground()), patch('engine._subject_head_top',return_value=85), patch('engine._smart_crop_box',wraps=e._smart_crop_box) as crop:
            e.render_photo(raw_image(),background='solid',refine_framing=False)
        self.assertEqual(crop.call_args.kwargs['head_top_hint'],85)

    def test_optional_cleanup_does_not_replace_skin_chroma(self):
        photo=Image.new('RGB',(400,500),(140,90,60))
        ImageDraw.Draw(photo).ellipse((100,210,145,260),fill=(100,64,43))
        result=np.asarray(e._retouch_skin(photo,(60,60,280,360)),dtype=float)
        before=np.asarray(photo,dtype=float)
        # Original channel ratios should survive tonal smoothing, including
        # the skin-mask boundaries around dark distinguishing features.
        self.assertLess(float(np.abs(result[:,:,0]/result[:,:,1]-before[:,:,0]/before[:,:,1]).max()),.04)
        self.assertLess(float(np.abs(result[:,:,1]/result[:,:,2]-before[:,:,1]/before[:,:,2]).max()),.04)

    def test_background_spill_cleanup_only_changes_soft_edges(self):
        # Brown foreground photographed over red. A half-opacity boundary has
        # red contamination that should disappear when composed onto white.
        source=Image.new('RGB',(20,20),(230,30,20))
        alpha=Image.new('L',(20,20),0)
        ImageDraw.Draw(source).rectangle((5,0,19,19),fill=(80,50,30))
        ImageDraw.Draw(source).line((4,0,4,19),fill=(155,40,25))
        ImageDraw.Draw(alpha).rectangle((5,0,19,19),fill=255)
        ImageDraw.Draw(alpha).line((4,0,4,19),fill=128)
        before=Image.composite(source,Image.new('RGB',source.size,'white'),alpha)
        after=e._composite_on_background(source,alpha,(255,255,255))
        a=np.asarray(after);b=np.asarray(before)
        self.assertLess(int(a[10,4,0]),int(b[10,4,0]))
        self.assertTrue(np.array_equal(a[:,5:],b[:,5:]))
        self.assertTrue(np.array_equal(a[:,:4],b[:,:4]))
        self.assertEqual(alpha.getpixel((4,10)),128)

    def test_optional_cleanup_preserves_moles_and_scars(self):
        for colour in ((85,55,40),(155,105,80),(220,175,150)):
            photo=Image.new('RGB',(500,600),colour)
            d=ImageDraw.Draw(photo)
            d.ellipse((165,330,171,336),fill=(20,15,10))
            d.line((330,330,345,355),fill=(40,30,25),width=3)
            before=np.asarray(photo)
            after=np.asarray(e._retouch_skin(photo,(100,100,300,400)))
            self.assertTrue(np.array_equal(after[329:338,164:173],before[329:338,164:173]))
            scar=(before==np.array((40,30,25))).all(axis=2)
            self.assertTrue(np.array_equal(after[scar],before[scar]))
            self.assertTrue(np.array_equal((after==np.array((40,30,25))).all(axis=2),scar))

    def test_original_background_never_requires_rembg(self):
        with patch('engine._face_box',return_value=FACE), patch('engine._eye_line_angle',return_value=None), patch('engine._remove_background',side_effect=ImportError('not installed')) as remove:
            result=e.render_photo(raw_image())
        self.assertEqual(result.size,(413,531));remove.assert_not_called()

    def test_optional_framing_model_failure_is_a_warning(self):
        with patch('engine._face_box',return_value=FACE), patch('engine._eye_line_angle',return_value=0), patch('engine._remove_background',side_effect=RuntimeError('model unavailable')):
            report={};result=e.render_photo(raw_image(),refine_framing=True,diagnostics=report)
        self.assertEqual(result.size,(413,531))
        self.assertIn('optional_segmentation_unavailable',{w['code'] for w in report['warnings']})

    def test_replacement_model_failure_does_not_return_original(self):
        with patch('engine._face_box',return_value=FACE), patch('engine._eye_line_angle',return_value=0), patch('engine._remove_background',side_effect=RuntimeError('model unavailable')):
            with self.assertRaisesRegex(RuntimeError,'unavailable'):
                e.render_photo(raw_image(),background='solid')
        self.assertFalse(e._PHOTO_CACHE);self.assertFalse(e._SEGMENT_CACHE)

    def test_invalid_segmentation_masks_are_rejected(self):
        for mask in (Image.new('RGBA',(600,800),(0,0,0,0)),Image.new('RGBA',(600,800),(100,80,60,255)),foreground((300,400))):
            with patch('engine._face_box',return_value=None), patch('engine._remove_background',return_value=mask):
                with self.assertRaises(RuntimeError):e.render_photo(raw_image(),background='solid')
        self.assertFalse(e._SEGMENT_CACHE)

    def test_missing_face_and_unavailable_detector_are_structured(self):
        for available,expected in ((True,'missing_face'),(False,'face_detection_unavailable')):
            def detection(image,diagnostics):
                diagnostics['face_detection_available']=available
                diagnostics['face_count']=0
                return None
            with patch('engine._face_box',side_effect=detection):
                report={};result=e.render_photo(raw_image(),diagnostics=report)
            self.assertEqual(result.size,(413,531))
            self.assertIn(expected,{w['code'] for w in report['warnings']})

    def test_failed_face_model_is_logged(self):
        with patch('engine._landmarker',side_effect=OSError('libEGL.so.1 missing')):
            with self.assertLogs('uvicorn.error','ERROR') as logs:
                self.assertIsNone(e._landmark_geometry(Image.new('RGB',(300,300))))
        self.assertIn('libEGL',logs.output[0])

    def test_multiple_faces_are_not_silently_reduced_to_largest(self):
        def detection(image,diagnostics):
            diagnostics['face_count']=2
            return FACE
        with patch('engine._face_box',side_effect=detection):
            with self.assertRaises(e.PhotoValidationError) as context:e.render_photo(raw_image())
        self.assertEqual(context.exception.warnings[0]['code'],'multiple_faces')

    def test_resolution_edges_eyes_and_turn_review(self):
        with patch('engine._face_box',return_value=(.01,.05,.5,.4)), patch('engine._eye_line_angle',return_value=None):
            report={};e.render_photo(raw_image((300,400)),diagnostics=report)
        codes={w['code'] for w in report['warnings']}
        self.assertTrue({'low_resolution','head_near_edge','uncertain_eyes'}<=codes)
        with self.assertRaises(e.PhotoValidationError):e.render_photo(raw_image((80,100)))

    def test_large_tilt_and_disagreeing_eye_estimates_are_not_rotated(self):
        for estimates,code in (([20],'excessive_tilt'),([6,0],'uncertain_straightening')):
            with patch('engine._face_box',return_value=FACE), patch('engine._eye_line_angle',side_effect=estimates), patch('engine._straighten_portrait',side_effect=AssertionError('unsafe rotation')):
                report={};e.render_photo(raw_image(),straighten=True,diagnostics=report)
            self.assertIn(code,{w['code'] for w in report['warnings']})

    def test_uncertain_mask_returns_review_warning(self):
        mask=foreground()
        alpha=np.tile(np.linspace(0,255,600).astype('uint8'),(800,1))
        mask.putalpha(Image.fromarray(alpha))
        report={};e._validate_foreground(mask,mask.size,report)
        self.assertIn('uncertain_segmentation',{w['code'] for w in report['warnings']})

    def test_default_replacement_does_not_warp_shoulders(self):
        with patch('engine._face_box',return_value=FACE), patch('engine._eye_line_angle',return_value=0), patch('engine._remove_background',return_value=foreground()), patch('engine._shoulder_slope',return_value=(.1,'corrected')), patch('engine._level_shoulders',side_effect=AssertionError('default warp')):
            report={};photo=e.render_photo(raw_image(),background='solid',diagnostics=report)
        self.assertEqual(photo.size,(413,531))
        self.assertEqual(report['shoulders'],'not-adjusted')
        self.assertIn('uneven_shoulders',{w['code'] for w in report['warnings']})

    def test_processed_cache_reuses_settings_and_returns_independent_copies(self):
        raw=raw_image()
        with patch('engine.render_photo',wraps=e.render_photo) as render, patch('engine._face_box',return_value=None):
            first,report=e.cached_render_photo(raw,preset='35x45')
            first.putpixel((0,0),(0,0,0));report['warnings'].clear()
            second,second_report=e.cached_render_photo(raw,preset='35x45')
            self.assertEqual(render.call_count,1)
            self.assertNotEqual(second.getpixel((0,0)),(0,0,0))
            self.assertTrue(second_report['warnings'])
            e.cached_render_photo(raw,preset='us-2x2')
            self.assertEqual(render.call_count,2)

    def test_cache_is_bounded_and_expires(self):
        with patch('engine._face_box',return_value=None):
            for index in range(10):e.cached_render_photo(raw_image(colour=(120+index,100,80)))
        self.assertLessEqual(len(e._PHOTO_CACHE),8)
        self.assertLessEqual(len(e._CACHE_TIMERS),10)
        future=max(entry[0] for entry in e._PHOTO_CACHE.values())+1
        with patch('engine.monotonic',return_value=future):
            for key in list(e._PHOTO_CACHE):self.assertIsNone(e._cache_get(e._PHOTO_CACHE,key))
        self.assertFalse(e._PHOTO_CACHE)
        self.assertFalse(e._CACHE_TIMERS)

    def test_segmentation_reused_across_background_colours(self):
        with patch('engine._face_box',return_value=None), patch('engine._remove_background',return_value=foreground()) as remove:
            white,_=e.cached_render_photo(raw_image(),background='solid',bg_color='#ffffff')
            blue,_=e.cached_render_photo(raw_image(),background='solid',bg_color='#0000ff')
        self.assertEqual(remove.call_count,1)
        self.assertEqual(white.getpixel((0,0)),(255,255,255))
        self.assertEqual(blue.getpixel((0,0)),(0,0,255))

    def test_preview_and_all_exports_share_one_processing_result(self):
        raw=raw_image()
        async def request(kind,copies=4):
            upload=UploadFile(filename='portrait.png',file=BytesIO(raw))
            return await main.render(photo=upload,export=kind,copies=copies)
        with patch('engine.render_photo',wraps=e.render_photo) as render, patch('engine._face_box',return_value=None):
            preview=asyncio.run(request('png'))
            repeat=asyncio.run(request('png'))
            self.assertEqual(preview.body,repeat.body)
            self.assertTrue(json.loads(preview.headers['X-Photo-Warnings']))
            sheet=asyncio.run(request('sheet-png',6))
            jpeg=asyncio.run(request('jpg'))
            doc=asyncio.run(request('docx',8))
            pdf=asyncio.run(request('pdf'))
            self.assertEqual(render.call_count,1)
        self.assertEqual(Image.open(BytesIO(preview.body)).size,(413,531))
        sheet_image=Image.open(BytesIO(sheet.body))
        self.assertEqual(sheet_image.size,(1800,1200))
        self.assertAlmostEqual(Image.open(BytesIO(jpeg.body)).info['dpi'][0],300,delta=1)
        from docx import Document
        word=Document(BytesIO(doc.body));self.assertEqual(len(word.element.xpath('//wp:anchor')),8)
        self.assertAlmostEqual(word.sections[0].page_width.inches,6)
        self.assertAlmostEqual(word.sections[0].page_height.inches,4)
        self.assertIn(b'/MediaBox [ 0 0 432 288 ]',pdf.body)
        # The sheet contains exactly the processed preview pixels at its placed origin.
        photo=Image.open(BytesIO(preview.body)).convert('RGB')
        positions=e.sheet_positions(photo,copies=6)
        x,y=positions[0]
        self.assertTrue(np.array_equal(np.asarray(sheet_image.crop((x,y,x+413,y+531))),np.asarray(photo)))

    def test_background_colours_share_one_cutout(self):
        raw=raw_image()
        mask=foreground()
        async def request(**form):
            upload=UploadFile(filename='portrait.png',file=BytesIO(raw))
            return await main.render(photo=upload,export='png',natural_retouch=False,shoulder_balance=False,**form)
        with patch('engine.render_photo',wraps=e.render_photo) as render, patch('engine._face_box',return_value=FACE), \
                patch('engine._eye_line_angle',return_value=None), patch('engine._remove_background',return_value=mask):
            cutout=Image.open(BytesIO(asyncio.run(request(background='transparent')).body))
            white=Image.open(BytesIO(asyncio.run(request(background='solid',bg_color='#ffffff')).body))
            blue=Image.open(BytesIO(asyncio.run(request(background='solid',bg_color='#0000ff')).body))
            self.assertEqual(render.call_count,1)
        self.assertEqual(cutout.mode,'RGBA')
        self.assertEqual(blue.getpixel((0,0))[:3],(0,0,255))
        self.assertEqual(white.getpixel((0,0))[:3],(255,255,255))
        self.assertEqual(white.size,cutout.size)

    def test_usage_log_records_settings_feedback_and_insights(self):
        import tempfile, pathlib, insights
        with tempfile.TemporaryDirectory() as tmp, patch.object(usage_log,'ENABLED',True), \
                patch.object(usage_log,'DATA_DIR',pathlib.Path(tmp)), patch.object(usage_log,'DB_PATH',pathlib.Path(tmp)/'u.db'), \
                patch.object(usage_log,'_conn',None), patch('engine._face_box',return_value=None):
            upload_id=asyncio.run(main.upload(UploadFile(filename='p.png',file=BytesIO(raw_image()))))['upload_id']
            asyncio.run(main.render(upload_id=upload_id,export='png',zoom=1.1))
            main.feedback(main.Feedback(upload_id=upload_id,rating=-1,settings={'preset':'35x45'}))
            events=usage_log.events()
            self.assertEqual([ev['kind'] for ev in events],['preview','feedback'])
            self.assertEqual(events[0]['settings']['zoom'],1.1)
            self.assertNotIn(upload_id,json.dumps(events))  # only a one-way hash is stored
            report=insights.analyse(events)
            self.assertEqual(report['sessions'],1)
            self.assertEqual(report['thumbs']['up_rate'],0)
            usage_log._conn.close()
        with self.assertRaises(main.HTTPException):main.feedback(main.Feedback(upload_id='x',rating=5))

    def test_plain_render_does_not_wait_for_a_cutout(self):
        import threading
        started,release=threading.Event(),threading.Event()
        def process(raw,diagnostics,**options):
            if options.get('background')=='transparent':started.set();release.wait(5)
            diagnostics['warnings']=[];return Image.new('RGB',(40,50))
        async def scenario():
            uid=main._store_upload(raw_image())
            with patch('engine.render_photo',side_effect=process) as render:
                slow=asyncio.create_task(main.render(upload_id=uid,background='transparent',export='preview'))
                await asyncio.to_thread(started.wait,5)
                class Req:
                    def __init__(self,purpose,gone=False):self.headers={'X-Purpose':purpose};self.gone=gone
                    async def is_disconnected(self):return self.gone
                try:
                    quick=await asyncio.wait_for(main.render(upload_id=uid,export='preview'),2)
                    busy=await main.render(upload_id=uid,preset='uk',export='preview',request=Req('prefetch'))
                    left=await main.render(upload_id=uid,preset='uk',background='transparent',export='preview',request=Req('preview',True))
                    again=await main.render(upload_id=uid,export='preview',request=Req('prefetch'))
                finally:release.set()
                await slow
                return quick,busy,left,again,render.call_count
        quick,busy,left,again,calls=asyncio.run(scenario())
        self.assertEqual((quick.status_code,quick.media_type),(200,'image/webp'))
        self.assertEqual(busy.status_code,204)   # a prefetch never competes
        self.assertEqual(left.status_code,204)   # abandoned while queued: not processed
        self.assertEqual(again.status_code,200)  # already processed: served at once
        self.assertEqual(calls,2)

    def test_tilted_and_original_size_share_one_model_run(self):
        photo=Image.new('RGB',(300,400),(200,200,200));ImageDraw.Draw(photo).ellipse((80,60,220,400),fill=(90,60,50))
        cut=foreground((300,400))
        with patch('rembg.remove',return_value=cut) as model,patch('engine._background_session'):
            e._cached_foreground(photo,100.)
            level=e._rotate_upright(photo,5,(150,150))
            result=e._cached_foreground(level,100.,(photo,5,(150,150)))
        self.assertEqual(model.call_count,1)
        self.assertEqual((result.size,result.mode),((300,400),'RGBA'))

    def test_original_size_keeps_the_uploaded_frame(self):
        raw=raw_image((640,480))
        with patch('engine._face_box',return_value=FACE), patch('engine._eye_line_angle',return_value=None), \
                patch('engine._remove_background',return_value=foreground((640,480))):
            kept=e.render_photo(raw,preset='original')
            cut=e.render_photo(raw,preset='original',background='transparent')
        self.assertEqual(kept.size,(640,480))
        self.assertEqual((cut.size,cut.mode),((640,480),'RGBA'))
        async def sheet():
            return await main.render(photo=UploadFile(filename='p.png',file=BytesIO(raw)),preset='original',export='pdf')
        with self.assertRaises(main.HTTPException) as ctx:asyncio.run(sheet())
        self.assertEqual(ctx.exception.status_code,400)

    def test_large_photos_are_processed_at_working_size(self):
        big=e.load_photo(raw_image((3000,4000),fmt='JPEG'))
        self.assertEqual(max(big.size),e.WORK_MAX_SIDE)
        self.assertEqual(e.load_photo(raw_image()).size,(600,800))

    def test_original_size_downloads_at_the_uploaded_size(self):
        rng=np.random.default_rng(3)
        photo=Image.fromarray(rng.integers(100,112,(3200,2400,3),dtype=np.uint8))
        out=BytesIO();photo.save(out,'PNG');raw=out.getvalue()
        working=e.load_photo(raw)
        async def request(kind):
            with patch('engine.render_photo',return_value=working):
                r=await main.render(photo=UploadFile(filename='p.png',file=BytesIO(raw)),preset='original',export=kind)
            return Image.open(BytesIO(r.body))
        saved=asyncio.run(request('png'))
        self.assertEqual(saved.size,(2400,3200))
        # An unedited photo comes back as it was uploaded, fine detail included.
        self.assertLess(np.abs(np.asarray(saved).astype(int)-np.asarray(photo)).mean(),1.5)
        self.assertEqual(asyncio.run(request('jpg')).size,(2400,3200))
        self.assertEqual(max(asyncio.run(request('preview')).size),e.PREVIEW_MAX_SIDE)
        cut=working.convert('RGBA');cut.putalpha(Image.new('L',working.size,0))
        self.assertEqual((e.at_uploaded_size(raw,cut).size,e.at_uploaded_size(raw,cut).mode),((2400,3200),'RGBA'))

    def test_low_resolution_photo_without_landmarks_renders(self):
        small=Image.new('RGB',(300,400),'#8aa');ImageDraw.Draw(small).ellipse((90,90,210,240),fill='#e0b090')
        raw=BytesIO();small.save(raw,'JPEG')
        with patch('engine._landmark_geometry',return_value=None):
            e.render_photo(raw.getvalue())

    def test_face_proposals_merge_duplicates_and_warn_on_small_patterns(self):
        boxes=np.array(((50,60,200,200),(54,64,196,196),(410,500,40,40)))
        with patch('cv2.CascadeClassifier') as cascade,patch('engine._eye_line_angle',return_value=None):
            cascade.return_value.detectMultiScale.return_value=boxes
            report={};face=e._face_box(Image.new('RGB',(600,800)),diagnostics=report)
        self.assertIsNotNone(face)
        self.assertEqual(report['face_count'],1)
        self.assertEqual(report['possible_extra_faces'],1)
        boxes=np.array(((50,60,200,200),(330,80,180,180)))
        with patch('cv2.CascadeClassifier') as cascade:
            cascade.return_value.detectMultiScale.return_value=boxes
            report={};e._face_box(Image.new('RGB',(600,800)),diagnostics=report)
        self.assertEqual(report['face_count'],2)

    def test_manual_framing_cannot_bypass_multiple_face_validation(self):
        def detection(image,diagnostics):diagnostics['face_count']=2;return FACE
        with patch('engine._face_box',side_effect=detection):
            with self.assertRaises(e.PhotoValidationError):e.render_photo(raw_image(),face_centered=False)

    def test_detector_failure_clears_stale_detection_metadata(self):
        with patch('cv2.CascadeClassifier',side_effect=RuntimeError('detector failed')):
            report={'face_count':2,'possible_extra_faces':3}
            self.assertIsNone(e._face_box(Image.new('RGB',(600,800)),diagnostics=report))
        self.assertEqual(report['face_count'],0)
        self.assertFalse(report['face_detection_available'])

    def test_cache_expires_without_another_request(self):
        import time
        with patch('engine._CACHE_TTL',.04),patch('engine._face_box',return_value=None):
            e.cached_render_photo(raw_image())
        time.sleep(.12)
        self.assertFalse(e._PHOTO_CACHE)
        self.assertFalse(e._CACHE_TIMERS)

    def test_concurrent_identical_requests_process_once(self):
        from concurrent.futures import ThreadPoolExecutor
        import time
        def process(raw,diagnostics,**options):
            time.sleep(.04)
            diagnostics['warnings']=[]
            return Image.new('RGB',(413,531),(100,80,60))
        with patch('engine.render_photo',side_effect=process) as render:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(e.cached_render_photo,raw_image()) for _ in range(2)]
                results=[f.result() for f in futures]
            self.assertEqual(render.call_count,1)
        self.assertEqual(e.image_bytes(results[0][0]),e.image_bytes(results[1][0]))

    def test_crop_failure_is_structured(self):
        with patch('engine._face_box',return_value=FACE),patch('engine._eye_line_angle',return_value=0),patch('engine._smart_crop_box',side_effect=ValueError('Full head cannot fit')):
            with self.assertRaises(e.PhotoValidationError) as context:e.render_photo(raw_image())
        self.assertIn('insufficient_framing',{w['code'] for w in context.exception.warnings})

    def test_api_model_failure_is_explicit_and_structured(self):
        async def request():
            return await main.render(photo=UploadFile(filename='portrait.png',file=BytesIO(raw_image())),background='solid')
        with patch('engine._face_box',return_value=None),patch('engine._remove_background',side_effect=RuntimeError('Model unavailable')):
            with self.assertRaises(HTTPException) as context:asyncio.run(request())
        self.assertEqual(context.exception.status_code,503)
        self.assertEqual(context.exception.detail['warnings'][0]['code'],'processing_unavailable')
        self.assertFalse(e._PHOTO_CACHE)

    def test_pixel_head_boundary_needs_no_segmentation(self):
        photo=Image.new('RGB',(800,1200),'white')
        ImageDraw.Draw(photo).ellipse((250,210,550,600),fill=(80,50,30))
        top=e._pixel_head_top(photo,(.35,.25,.3,.25))
        self.assertIsNotNone(top)
        self.assertAlmostEqual(top,210,delta=8)
        self.assertIsNone(e._pixel_head_top(Image.new('RGB',photo.size,'white'),(.35,.25,.3,.25)))

    def test_api_failure_has_structured_warnings(self):
        async def request():
            return await main.render(photo=UploadFile(filename='portrait.png',file=BytesIO(raw_image())))
        def detection(image,diagnostics):diagnostics['face_count']=2;return FACE
        with patch('engine._face_box',side_effect=detection):
            with self.assertRaises(HTTPException) as context:asyncio.run(request())
        self.assertEqual(context.exception.status_code,422)
        self.assertEqual(context.exception.detail['warnings'][0]['code'],'multiple_faces')

    def test_supported_upload_formats_and_original_bytes_unchanged(self):
        for fmt in ('PNG','JPEG','WEBP'):
            raw=raw_image(fmt=fmt);before=bytes(raw)
            with patch('engine._face_box',return_value=None):e.cached_render_photo(raw)
            self.assertEqual(raw,before)


if __name__=='__main__':unittest.main()


class StudioSkinTests(unittest.TestCase):
    def _face(self, skin=(120,80,60)):
        from math import cos, sin, pi
        image=Image.new('RGB',(600,700),(240,240,240))
        d=ImageDraw.Draw(image)
        d.ellipse((150,120,450,560),fill=skin)
        pts=np.zeros((478,2),np.float32)
        for i,idx in enumerate(e.FACE_OVAL):
            t=2*pi*i/len(e.FACE_OVAL)-pi/2
            pts[idx]=(300+148*cos(t),340+218*sin(t))
        def ring(group,cx,cy,rx,ry):
            for i,idx in enumerate(group):
                t=2*pi*i/len(group);pts[idx]=(cx+rx*cos(t),cy+ry*sin(t))
        ring(e._PROTECT[0],240,300,32,12);ring(e._PROTECT[1],360,300,32,12)
        ring(e._PROTECT[2],240,268,36,6);ring(e._PROTECT[3],360,268,36,6)
        ring(e._PROTECT[4],300,460,50,18);ring(e.NOSE,300,380,26,30)
        d.ellipse((222,294,258,306),fill=(25,20,18));d.ellipse((252,448,348,472),fill=(110,50,55))
        return image,pts

    def test_shine_is_reduced_and_identity_regions_untouched(self):
        image,pts=self._face()
        d=ImageDraw.Draw(image)
        d.ellipse((200,360,240,400),fill=(175,150,140))     # glare on a cheek
        d.ellipse((368,400,374,406),fill=(40,25,20))        # mole
        before=np.asarray(image).astype(int)
        after=np.asarray(e._studio_skin(image,pts)).astype(int)
        lum=lambda a:a[...,:3].mean(-1)
        self.assertLess(lum(after[372:388,212:228]).mean(),lum(before[372:388,212:228]).mean()-15)
        self.assertLessEqual(np.abs(after[401:405,369:373]-before[401:405,369:373]).max(),3)
        self.assertTrue(np.array_equal(after[294:307,222:259],before[294:307,222:259]))
        self.assertTrue(np.array_equal(after[448:473,252:349],before[448:473,252:349]))
        self.assertTrue(np.array_equal(after[:100],before[:100]))


class HighResolutionAndEdgeTests(unittest.TestCase):
    def test_600_dpi_keeps_physical_sizes_in_every_export(self):
        from docx import Document
        with patch.multiple(e,DPI=600,PAPER_W=3600,PAPER_H=2400):
            self.assertEqual(e.photo_pixels(e.PRESETS['35x45']),(827,1063))
            photo=Image.new('RGB',(827,1063),(90,60,40))
            sheet,count=e.make_sheet(photo)
            self.assertEqual(sheet.size,(3600,2400));self.assertEqual(count,4)
            self.assertAlmostEqual(float(Image.open(BytesIO(e.image_bytes(photo))).info['dpi'][0]),600,delta=.01)
            import re
            xml=Document(BytesIO(e.word_bytes(photo,copies=4))).element.xml
            widths=[int(v) for v in re.findall(r'<wp:extent cx="(\d+)"',xml)]
            self.assertEqual(len(widths),4)
            # 35 mm = 1260000 EMU; pixel rounding at 600 DPI stays within 0.05 mm.
            for cx in widths:self.assertAlmostEqual(cx,1260000,delta=1800)
            self.assertTrue(e.pdf_bytes(sheet).startswith(b'%PDF'))

    def test_hair_edge_follows_strands_without_backdrop_halo(self):
        h,w=1000,600
        rgb=np.full((h,w,3),(225,205,185),np.float32)
        yy,xx=np.indices((h,w))
        rgb[yy>500]=(35,30,28)                         # dark hair mass
        strands=(yy>470)&(yy<=500)&((xx//12)%2==0)     # curls above it
        rgb[strands]=(35,30,28)
        rgb[(yy>440)&(yy<=470)]*=.9                    # wall shading near the head
        image=Image.fromarray(rgb.astype('uint8'))
        model=np.zeros((h,w),np.float32);model[yy>496]=1.  # smooth model outline
        alpha=e._key_hair_edge(image,model)
        self.assertGreater(alpha[490,30],.9)           # strand outside the model outline
        self.assertLess(alpha[490,42],.2)              # gap outside the outline
        self.assertLess(alpha[499,42],.3)              # gap just inside the outline
        self.assertLess(alpha[455,100],.1)             # shaded wall stays transparent
        self.assertEqual(alpha[700,100],1.)

    def test_studio_skin_leaves_glare_free_skin_bit_exact(self):
        image,pts=StudioSkinTests()._face()
        before=np.asarray(image)
        after=np.asarray(e._studio_skin(image,pts))
        self.assertTrue(np.array_equal(after,before))


class HairTipTests(unittest.TestCase):
    def test_pale_tips_darken_but_shaded_forehead_and_face_do_not(self):
        _,pts=StudioSkinTests()._face()
        image=Image.new('RGB',(600,700),(255,255,255))
        d=ImageDraw.Draw(image)
        d.ellipse((120,30,480,360),fill=(35,30,28))            # hair
        d.ellipse((120,30,480,360),outline=(160,148,135),width=9)  # pale backlit tips
        d.ellipse((150,95,450,560),fill=(120,80,60))           # skin, above the landmark outline too
        d.rectangle((270,106,330,118),fill=(78,50,38))         # shaded forehead skin near the hairline
        alpha=Image.new('L',image.size,0)
        ImageDraw.Draw(alpha).ellipse((120,30,480,360),fill=255)
        ImageDraw.Draw(alpha).ellipse((150,95,450,560),fill=255)
        before=np.asarray(image).astype(int)
        after=np.asarray(e._hair_tips(image,alpha,pts)).astype(int)
        lum=lambda a:a[...,:3]@np.array([.299,.587,.114])
        self.assertLess(lum(after[34:38,296:304]).mean(),lum(before[34:38,296:304]).mean()-60)
        self.assertTrue(np.array_equal(after[106:119,270:331],before[106:119,270:331]))
        skin=np.zeros(before.shape[:2],bool)
        yy,xx=np.indices(skin.shape)
        skin[((xx-300)/146.)**2+((yy-327)/229.)**2<1]=True     # inside the skin ellipse
        self.assertTrue(np.array_equal(after[skin],before[skin]))


class CurlDetailTests(unittest.TestCase):
    def _head(self):
        _,pts=StudioSkinTests()._face()
        image=Image.new('RGB',(600,700),(255,255,255))
        d=ImageDraw.Draw(image)
        d.ellipse((120,30,480,360),fill=(40,34,30))            # hair
        arcs=Image.new('L',image.size,0);da=ImageDraw.Draw(arcs)
        for x in range(232,352,24):
            for y in (48,70):
                da.arc((x,y,x+18,y+16),200,340,fill=255,width=2)  # faint coil highlights
        dots=Image.new('L',image.size,0);dd=ImageDraw.Draw(dots)
        for y in range(150,206,12):
            for x in (148,166):
                dd.rectangle((x,y,x+1,y+1),fill=255)             # isolated speckle
        image.paste((58,50,45),mask=arcs);image.paste((58,50,45),mask=dots)
        d.ellipse((150,95,450,560),fill=(120,80,60))           # skin
        alpha=Image.new('L',image.size,0)
        ImageDraw.Draw(alpha).ellipse((120,30,480,360),fill=255)
        ImageDraw.Draw(alpha).ellipse((150,95,450,560),fill=255)
        return image,alpha,pts,np.asarray(arcs)>0,np.asarray(dots)>0

    def test_coil_highlights_are_lifted_while_speckle_and_skin_are_not(self):
        image,alpha,pts,arcs,dots=self._head()
        strands=e._strand_map(image,(0,0,600,700),(600,700),300.)
        before=np.asarray(image).astype(int)
        after=np.asarray(e._hair_curls(image,alpha,pts,strands)).astype(int)
        lum=lambda a:a[...,:3]@np.array([.299,.587,.114])
        hair=lum(before)<40
        def contrast(img,mask):
            ring=np.zeros_like(mask)
            ys,xs=np.nonzero(mask)
            ring[max(0,ys.min()-6):ys.max()+7,max(0,xs.min()-6):xs.max()+7]=True
            return lum(img)[mask].mean()-lum(img)[ring&hair&~mask].mean()
        self.assertGreater(contrast(after,arcs),contrast(before,arcs)*1.3)
        self.assertLessEqual(contrast(after,dots),contrast(before,dots))
        skin=np.zeros(before.shape[:2],bool)
        yy,xx=np.indices(skin.shape)
        skin[((xx-300)/146.)**2+((yy-327)/229.)**2<1]=True
        self.assertTrue(np.array_equal(after[skin],before[skin]))
        self.assertTrue(np.array_equal(after[alpha_np:=np.asarray(alpha)==0],before[alpha_np]))

    def test_without_a_strand_map_nothing_changes(self):
        image,alpha,pts,_,_=self._head()
        self.assertIs(e._hair_curls(image,alpha,pts,None),image)


class HairDepthTests(unittest.TestCase):
    def _head(self, hair=(40,34,30), skin=(120,80,60)):
        _,pts=StudioSkinTests()._face()
        image=Image.new('RGB',(600,700),(255,255,255))
        d=ImageDraw.Draw(image)
        d.ellipse((120,30,480,360),fill=hair)
        d.ellipse((150,95,450,560),fill=skin)
        alpha=Image.new('L',image.size,0)
        ImageDraw.Draw(alpha).ellipse((120,30,480,360),fill=255)
        ImageDraw.Draw(alpha).ellipse((150,95,450,560),fill=255)
        return image,alpha,pts

    lum=staticmethod(lambda a:a[...,:3]@np.array([.299,.587,.114]))

    def test_dark_hair_becomes_neutral_black_and_skin_and_marks_stay(self):
        image,alpha,pts=self._head()
        ImageDraw.Draw(image).ellipse((296,106,304,114),fill=(60,52,48))   # small mark on the forehead
        before=np.asarray(image).astype(int)
        after=np.asarray(e._hair_depth(image,alpha,pts)).astype(int)
        crown_b,crown_a=before[50:70,280:320].reshape(-1,3),after[50:70,280:320].reshape(-1,3)
        self.assertLess(self.lum(crown_a).mean(),self.lum(crown_b).mean()-8)
        spread=lambda px:(px.max(1)-px.min(1)).mean()
        self.assertLess(spread(crown_a),spread(crown_b)*.5)            # warm cast removed
        skin=np.zeros(before.shape[:2],bool)
        yy,xx=np.indices(skin.shape)
        skin[((xx-300)/146.)**2+((yy-327)/229.)**2<1]=True
        self.assertTrue(np.array_equal(after[skin],before[skin]))
        self.assertTrue(np.array_equal(after[104:117,294:307],before[104:117,294:307]))

    def test_lighter_hair_keeps_its_colour(self):
        image,alpha,pts=self._head(hair=(80,76,72),skin=(200,150,120))
        self.assertTrue(np.array_equal(np.asarray(e._hair_depth(image,alpha,pts)),np.asarray(image)))

    def test_thin_hair_at_the_hairline_is_darkened_but_shaded_skin_is_not(self):
        image,alpha,pts=self._head()
        d=ImageDraw.Draw(image)
        mix=tuple(round(.7*h+.3*s) for h,s in zip((40,34,30),(120,80,60)))
        d.ellipse((150,95,450,560),outline=mix,width=10)                # hair thinning into skin
        d.rectangle((200,150,230,170),fill=(78,52,39))                  # skin in shadow (same hue, darker)
        before=np.asarray(image).astype(int)
        after=np.asarray(e._hair_depth(image,alpha,pts)).astype(int)
        self.assertLess(self.lum(after[99:102,290:311]).mean(),self.lum(before[99:102,290:311]).mean()-5)
        self.assertTrue(np.array_equal(after[150:171,200:231],before[150:171,200:231]))


class OutlineTests(unittest.TestCase):
    lum=staticmethod(lambda a:np.asarray(a,dtype=np.float32)[...,:3]@np.array([.299,.587,.114]))

    def _wisps(self):
        h,w=1000,600
        rng=np.random.default_rng(3)
        rgb=np.full((h,w,3),(225,205,185),np.float32)+rng.normal(0,2,(h,w,1))   # wall with sensor noise
        yy,xx=np.indices((h,w))
        rgb[yy>500]=(35,30,28)                                                  # hair mass
        image=Image.fromarray(np.clip(rgb,0,255).astype('uint8'))
        d=ImageDraw.Draw(image)
        for x in range(60,360,40):                                              # faint out-of-focus curls
            d.line([(x,501),(x+5,492),(x,484),(x+5,476)],fill=(170,155,140),width=2)
        model=np.zeros((h,w),np.float32);model[yy>496]=1.
        return image,model

    def test_out_of_focus_curls_become_wisps_above_the_eye_line_only(self):
        image,model=self._wisps()
        on=lambda a:a[478:492,60:370][self.lum(np.asarray(image))[478:492,60:370]<190].mean()
        wisps=e._key_hair_edge(image,model,hair_limit=700.)
        self.assertGreater(on(wisps),.2)                                        # curls kept as wisps
        self.assertLess(wisps[478:495,400:590].max(),.05)                       # plain (noisy) wall stays clear
        self.assertLess(on(e._key_hair_edge(image,model)),.05)                  # no landmarks: unchanged keying
        self.assertLess(on(e._key_hair_edge(image,model,hair_limit=300.)),.05)  # below the eye line: none

    def test_tip_colour_keeps_texture_without_a_dark_rim(self):
        _,pts=StudioSkinTests()._face()
        image=Image.new('RGB',(600,700),(255,255,255))
        d=ImageDraw.Draw(image)
        d.ellipse((120,30,480,360),fill=(35,30,28))
        d.ellipse((120,30,480,360),outline=(160,148,135),width=9)
        d.ellipse((150,95,450,560),fill=(120,80,60))
        alpha=Image.new('L',image.size,0)
        ImageDraw.Draw(alpha).ellipse((120,30,480,360),fill=255)
        ImageDraw.Draw(alpha).ellipse((150,95,450,560),fill=255)
        L=self.lum(e._hair_tips(image,alpha,pts))
        self.assertGreater(L[31:33,290:311].mean(),L[55:70,290:311].mean()-2)   # edge hair not darker than the rest

    def test_finish_sharpening_does_not_darken_the_outline(self):
        rng=np.random.default_rng(5)
        rgb=np.full((400,400,3),255.,np.float32)
        yy,xx=np.indices((400,400));disc=(xx-200)**2+(yy-200)**2<150**2
        rgb[disc]=np.array([30,28,26])+rng.normal(0,3,(int(disc.sum()),1))
        image=Image.fromarray(np.clip(rgb,0,255).astype('uint8'))
        alpha=Image.fromarray((disc*255).astype('uint8'))
        L=self.lum(e._studio_finish(image,(50,50,300,300),alpha))
        r=np.hypot(xx-200,yy-200)
        self.assertGreater(L[(r>144)&(r<148)].mean(),L[r<120].mean()-3)


class PoseTests(unittest.TestCase):
    def _geometry(self,shift=0.,yaw=0.,pitch=0.):
        _,pts=StudioSkinTests()._face()
        pts=pts.copy();pts[1]=(300+shift,380)          # nose tip
        pts[234]=(152,300);pts[454]=(448,300)          # cheek edges
        return {'count':1,'face':(.33,.28,.34,.3),'roll':0.,'yaw':yaw,'pitch':pitch,
                'eye_mid':(300.,300.),'chin':(300.,558.),'forehead':(300.,122.),'span':(150.,450.),'points':pts}

    def _codes(self,geometry):
        image,_=StudioSkinTests()._face()
        raw=BytesIO();image.save(raw,'PNG');d={}
        with patch('engine._landmark_geometry',return_value=geometry):
            e.render_photo(raw.getvalue(),diagnostics=d,natural_retouch=False)
        return [w['code'] for w in d['warnings']]

    def test_turned_head_and_lowered_chin_are_flagged(self):
        codes=self._codes(self._geometry(shift=40.,yaw=2.,pitch=14.))   # one cheek much wider
        self.assertIn('head_turned',codes);self.assertIn('head_pitched',codes)

    def test_straight_on_face_is_not_flagged(self):
        codes=self._codes(self._geometry())
        self.assertNotIn('head_turned',codes);self.assertNotIn('head_pitched',codes)

    def test_chin_limits_allow_for_natural_variation(self):
        for pitch,flagged in ((8.5,False),(-4.,False),(13.,True),(-7.,True)):
            with self.subTest(pitch=pitch):
                self.assertEqual('head_pitched' in self._codes(self._geometry(pitch=pitch)),flagged)

    def test_face_position_does_not_change_the_measured_angles(self):
        from PIL import ImageOps
        from skimage import data
        photo=Image.fromarray(data.astronaut())
        found=[]
        for border in ((0,0,0,0),(0,256,0,0),(0,0,0,256),(256,0,0,0)):
            geometry=e._landmark_geometry(ImageOps.expand(photo,border,fill=(200,200,200)))
            self.assertLess(geometry['pitch'],e.CHIN_LOWERED_MAX)
            found.append((geometry['pitch'],geometry['yaw']))
        self.assertLess(np.ptp(found,axis=0).max(),2.)


class BodyExtendTests(unittest.TestCase):
    def _photo(self):
        from PIL import Image
        H,W=400,400
        rgb=np.full((H,W,3),230,np.uint8); a=np.zeros((H,W),np.uint8)
        yy,xx=np.mgrid[:H,:W]
        head=((xx-200)/70.)**2+((yy-150)/95.)**2<=1
        body=(yy>=270)&(np.abs(xx-200)<150+(yy-270)*.5)
        rgb[head]=(120,80,60); a[head]=255
        rng=np.random.default_rng(1)
        rgb[body]=np.clip(40+rng.normal(0,6,(int(body.sum()),3)),0,255).astype(np.uint8); a[body]=255
        fg=Image.fromarray(np.dstack([rgb,a]),'RGBA')
        return Image.fromarray(rgb,'RGB'),fg

    def test_extends_short_photo_below_only(self):
        image,fg=self._photo()
        face=(.35,.45,.3,.3)   # chin at .78 of the height: too little below for 40x60
        out,fg2,added=e._extend_body(image,fg,face,140.,e.photo_pixels(e.PRESETS['40x60']))
        self.assertGreater(added,0)
        self.assertEqual(out.height,fg2.height)
        new=np.asarray(out,dtype=float); old=np.asarray(image,dtype=float)
        chin=int((face[1]+e.CHIN_IN_FACE*face[3])*image.height)
        self.assertTrue(np.array_equal(new[:chin+20],old[:chin+20]))   # head, face, neck untouched
        ext=np.asarray(fg2)[image.height:]
        self.assertTrue((ext[...,3]==ext[:1,:,3]).all())                     # silhouette runs straight down
        self.assertTrue(ext[0,:,3].any())
        body=ext[...,3]==255
        self.assertLess(abs(ext[...,:3][body].mean()-40),12)                   # clothing colour continues

    def test_extension_has_no_repeating_bands(self):
        from PIL import Image
        image,fg=self._photo()
        rgb=np.asarray(image).copy(); a=np.asarray(fg)[...,3]
        yy=np.arange(400)[:,None]
        fold=(18*np.sin(yy/3.)).astype(np.int16)      # strong horizontal folds in the band
        rgb=np.where(a[...,None]==255,np.clip(rgb.astype(np.int16)+fold[...,None],0,255),rgb).astype(np.uint8)
        image,fg=Image.fromarray(rgb),Image.fromarray(np.dstack([rgb,a]),'RGBA')
        out,fg2,added=e._extend_body(image,fg,(.35,.45,.3,.3),140.,e.photo_pixels(e.PRESETS['40x60']))
        ext=np.asarray(out,dtype=float)[image.height+20:,170:230].mean((1,2))
        self.assertLess(ext.std(),1.8)                   # folds are not copied down as bands

    def test_shirt_reaches_frame_edge_below_shoulders(self):
        image,fg=self._photo()
        A=np.asarray(fg).copy(); A[340:,:90,3]=0         # arm pulls away from the left edge
        from PIL import Image
        fg=Image.fromarray(A,'RGBA')
        out,fg2=e._fill_body_to_frame(image,fg,(30,0,370,400),300)   # body touches x=30 from y≈310
        B=np.asarray(fg2)[...,3]
        self.assertTrue((B[340:,30:90]==255).all())            # no background wedge at the edge
        self.assertFalse(B[:260,30].any())                  # beside the head stays background
        self.assertLess(abs(np.asarray(fg2)[340:,30:90,:3][...,0].mean()-40),12)

    def test_sliver_of_wall_beside_arm_is_closed(self):
        image,fg=self._photo()
        A=np.asarray(fg).copy(); A[:,:60,3]=0            # body never touches x=30: 30 px of wall
        from PIL import Image
        fg=Image.fromarray(A,'RGBA')
        out,fg2=e._fill_body_to_frame(image,fg,(30,0,370,400),300)
        B=np.asarray(fg2)[...,3]
        self.assertTrue((B[380:,30:60]==255).all())             # clothing runs to the frame
        self.assertFalse(B[:260,30].any())

    def test_sides_extend_shoulders_not_head(self):
        image,fg=self._photo()
        image,fg=image.crop((50,0,350,400)),fg.crop((50,0,350,400))   # narrow: shoulders touch both edges
        face=(.2667,.25,.4,.3)
        out,fg2,side=e._extend_sides(image,fg,face,40.,e.photo_pixels(e.PRESETS['us-2x2']))
        self.assertGreater(side,0)
        self.assertEqual(out.width,image.width+2*side)
        A=np.asarray(fg2)[...,3]
        self.assertTrue(np.array_equal(np.asarray(out)[:,side:side+image.width],np.asarray(image))
                        or (A[:,side:side+image.width]==np.asarray(fg)[...,3]).all())
        self.assertFalse(A[:250,:side].any())            # nothing added beside the head
        self.assertTrue(A[-1,:side].all())               # shoulders continue outward

    def test_crop_moves_eye_line_into_range(self):
        from PIL import Image
        img=Image.new('RGB',(1200,900))
        # Long face with low-set eyes: standard headroom would put eyes under 56%.
        face=(.3,.25,.4,.3)
        box=e._smart_crop_box(img,e.photo_pixels(e.PRESETS['us-2x2']),face,head_top_hint=0.,allow_top_pad=True)
        eyes=(face[1]+e.EYE_IN_FACE*face[3])*900
        frac=(box[3]-eyes)/(box[3]-box[1])
        self.assertGreaterEqual(frac,.56)
        self.assertLessEqual(frac,.69)

    def test_no_extension_when_photo_is_tall_enough(self):
        image,fg=self._photo()
        _,_,added=e._extend_body(image,fg,(.35,.1,.3,.3),5.,e.photo_pixels(e.PRESETS['35x45']))
        self.assertEqual(added,0)


class CaptureCheckTests(unittest.TestCase):
    """Photos only a retake can fix are flagged as errors."""

    def _geometry(self, eye_value, face_value, eye_texture=True):
        A=np.full((400,300,3),200,np.uint8)
        A[100:300,75:225]=face_value
        pts=np.zeros((478,2),np.float32); pts[:]=(150,200)
        right=[33,133,159,145,160,144,158,153]; left=[362,263,386,374,385,380,387,373]
        for idx,x0 in ((right,100),(left,170)):
            for k,i in enumerate(idx): pts[i]=(x0+(k%4)*10,150+(k//4)*10)
            patch=A[150:161,x0:x0+31]
            patch[:]=eye_value
            if eye_texture: patch[3:8,10:20]=255; patch[4:7,13:17]=10
        return Image.fromarray(A),{'points':pts,'face':(.25,.25,.5,.5)}

    def codes(self, image, geometry=None):
        r={'warnings':[]}; e._check_capture(image,geometry,r)
        return {w['code'] for w in r['warnings']}

    def test_black_and_white_photo_is_rejected(self):
        grey=Image.fromarray(np.tile(np.linspace(0,255,300,dtype=np.uint8),(400,1))).convert('RGB')
        self.assertIn('not_colour',self.codes(grey))
        img,_=self._geometry(60,(150,110,90))
        self.assertNotIn('not_colour',self.codes(img))

    def test_sunglasses_and_dark_face_are_rejected(self):
        img,g=self._geometry(20,(30,25,22),eye_texture=False)
        self.assertTrue({'eyes_obscured','face_underexposed'}<=self.codes(img,g))

    def test_visible_eyes_on_dark_skin_pass(self):
        img,g=self._geometry(70,(95,70,55))
        self.assertFalse({'eyes_obscured','face_underexposed'}&self.codes(img,g))


class CutMarkTests(unittest.TestCase):
    def test_marks_frame_each_photo_without_touching_it(self):
        photo=Image.new('RGB',e.photo_pixels(e.PRESETS['35x45']),'white')
        sheet,n=e.make_sheet(photo,copies=4)
        A=np.asarray(sheet)
        pos=e.sheet_positions(photo,copies=4); pw,ph=photo.size
        mask=np.zeros(A.shape[:2],bool)
        for x,y in pos:
            mask[y:y+ph,x:x+pw]=True
            self.assertTrue((A[y:y+ph,x:x+pw]==255).all())       # photo pixels untouched
        marks=(A[...,0]<255)&~mask
        self.assertGreater(marks.sum(),n*4*20)                    # marks were drawn around the photos
