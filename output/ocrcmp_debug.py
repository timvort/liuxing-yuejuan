# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from ocr_engine import OcrEngine

p = 'dist/流星阅卷/data/scans/英语/20261103_102753/sub_crops/card_069_主观1.jpg'
eng = OcrEngine()
img = eng._to_img(p)
H, W = img.shape[:2]
print('size', W, H)
rec = eng._v6_rec()
det = rec(img, use_det=True, use_cls=False, use_rec=False)
for bx in det.boxes:
    arr = np.asarray(bx)
    print('box x[%d,%d] y[%d,%d]' % (arr[:,0].min(), arr[:,0].max(),
                                     arr[:,1].min(), arr[:,1].max()))
