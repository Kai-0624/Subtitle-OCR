# Third-party notices

The `subtitleOCR` add-on bundles the following third-party components. They are
fetched at build time by `tools/fetch_vendor.py` and are redistributed inside
the add-on package (`_vendor/` and `models/`).

| Component | Version | License | Purpose |
| --- | --- | --- | --- |
| numpy | 2.1.3 (cp313, win_amd64) | BSD-3-Clause | Array operations for the OCR pipeline |
| onnxruntime (DirectML build) | 1.24.4 (cp313, win_amd64) | MIT | Inference runtime; includes the `CPUExecutionProvider` and `DmlExecutionProvider` |
| DirectML (`DirectML.dll`) | bundled with onnxruntime-directml 1.24.4 | MIT | GPU acceleration on DirectX 12 hardware |
| Microsoft Visual C++ runtime (`msvcp140-d64049c6e3865410a7dda6a7e9f0c575.dll`) | shipped inside the onnxruntime-directml 1.24.4 wheel | Microsoft Visual Studio redistributable licence (redistributable components) | C++ runtime required by the onnxruntime binaries |
| PP-OCRv4 detection model (`ch_PP-OCRv4_det_infer.onnx`) | as shipped in rapidocr-onnxruntime 1.4.4 | Apache-2.0 (PaddleOCR) | Text detection |
| PP-OCRv4 recognition model (`ch_PP-OCRv4_rec_infer.onnx`) | as shipped in rapidocr-onnxruntime 1.4.4 | Apache-2.0 (PaddleOCR) | Text recognition |
| PP-OCRv5 detection model (`ch_PP-OCRv5_det_mobile.onnx`) | RapidAI/RapidOCR ONNX release | Apache-2.0 (PaddleOCR) | Text detection |
| PP-OCRv5 recognition model (`ch_PP-OCRv5_rec_mobile.onnx`) | RapidAI/RapidOCR ONNX release | Apache-2.0 (PaddleOCR) | Text recognition |
| PP-OCRv6 detection model (`PP-OCRv6_det_small.onnx`) | RapidAI/RapidOCR ONNX release | Apache-2.0 (PaddleOCR) | Text detection |
| PP-OCRv6 recognition model (`PP-OCRv6_rec_small.onnx`) | RapidAI/RapidOCR ONNX release | Apache-2.0 (PaddleOCR) | Text recognition |
| PP-OCR character dictionaries (`ppocr_keys_v1.txt`, `ppocrv5_dict.txt`, `ppocrv6_dict.txt`) | PaddleOCR repository | Apache-2.0 (PaddleOCR) | CTC decoding |

Notes:

* Pillow is used for image resizing. It is provided by NVDA itself and is not
  redistributed with this add-on.
* The ONNX models are extracted from the `rapidocr-onnxruntime` wheels and the
  `RapidAI/RapidOCR` ONNX model repository, which redistribute the official
  PaddleOCR inference models. Only the model files are used; no RapidOCR source
  code is included.
* Windows OCR is provided by Windows itself through NVDA's `contentRecog`
  package; no image or model file is redistributed for it.
* No proprietary OCR engine or model is redistributed. The add-on only uses the
  open-source PP-OCR models bundled here, a model folder supplied by the user,
  or the recogniser built into Windows.
* Model releases that are no longer bundled are removed together with their
  notices.  The PP-OCRv6 pack was dropped in 0.8.0 and restored in 0.9.4, so it
  is listed above again.
* Exact file digests and download sources are recorded in
  `addon/globalPlugins/subtitleOCR/vendor_manifest.json` after running
  `tools/fetch_vendor.py`.

## License texts

* The add-on itself is licensed under the GNU General Public License, version 2
  or later.  The full text is in `COPYING.txt` (also shipped inside the add-on
  package).
* The bundled PP-OCR models and character dictionaries are Apache-2.0.  The full
  text is in `LICENSES/Apache-2.0.txt` (also shipped as
  `LICENSES/Apache-2.0.txt` inside the add-on package).
* numpy and onnxruntime ship their own licence files under
  `globalPlugins/subtitleOCR/_vendor/numpy-2.1.3.dist-info/` and
  `globalPlugins/subtitleOCR/_vendor/onnxruntime/LICENSE`.
