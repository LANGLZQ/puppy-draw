"""v1.2.0：图生图/蒙版局部重绘/ControlNet 节点 + PNG/PPM/BMP 解码。"""
import json, struct, tempfile, unittest, zlib
from pathlib import Path
from drawcore.core import (RasterImage, Workflow, blend_images, decode_bmp,
                           decode_png, decode_ppm, encode_bmp, encode_png,
                           encode_ppm, execute_placeholder, img2img_workflow,
                           is_img2img, load_image_file, to_comfy_api,
                           to_sdwebui_payload)
from drawcore.features import list_templates, load_template
from drawcore.cli import main as cli_main

def solid(w, h, rgb):
    return RasterImage(w, h, bytes(rgb) * (w * h))

class TestDecode(unittest.TestCase):
    def test_roundtrip_png_ppm_bmp(self):
        img = RasterImage(3, 2, bytes(range(18)))
        self.assertEqual(decode_png(encode_png(img)).rgb, img.rgb)
        self.assertEqual(decode_ppm(encode_ppm(img)).rgb, img.rgb)
        self.assertEqual(decode_bmp(encode_bmp(img)).rgb, img.rgb)

    def test_png_filters_and_rgba(self):
        # 手造带 Sub/Up 过滤的 RGBA PNG，验证解码器真处理过滤与 alpha 合成
        def chunk(tag, data):
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
        row0 = bytes([255, 0, 0, 255, 0, 255, 0, 128])
        # 第0行 Sub 过滤: 首像素原样, 次像素存差值
        f0 = bytes([1, 255, 0, 0, 255,
                    (0 - 255) & 255, 255, 0, (128 - 255) & 255])
        row1 = bytes([0, 0, 255, 255, 10, 20, 30, 255])
        f1 = bytes([2] + [(row1[i] - row0[i]) & 255 for i in range(8)])
        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(f0 + f1)) + chunk(b"IEND", b""))
        img = decode_png(png)
        self.assertEqual(img.rgb[0:3], bytes([255, 0, 0]))
        # 半透明绿与白底合成
        self.assertEqual(img.rgb[3:6], bytes([127, 255, 127]))
        self.assertEqual(img.rgb[6:9], bytes([0, 0, 255]))

    def test_load_image_errors_honest(self):
        with tempfile.TemporaryDirectory() as d:
            jpg = Path(d, "x.jpg"); jpg.write_bytes(b"\xff\xd8\xff\xe0fake")
            with self.assertRaises(ValueError):
                load_image_file(jpg)
            with self.assertRaises(ValueError):
                load_image_file(Path(d, "missing.png"))

class TestImg2Img(unittest.TestCase):
    def _files(self, d):
        src = Path(d, "in.png"); src.write_bytes(encode_png(solid(64, 64, (200, 30, 30))))
        mask = Path(d, "mask.png")
        mask.write_bytes(encode_png(RasterImage(
            64, 64, bytes([255, 255, 255]) * (32 * 64) + bytes([0, 0, 0]) * (32 * 64))))
        return src, mask

    def test_placeholder_blend_and_mask(self):
        with tempfile.TemporaryDirectory() as d:
            src, mask = self._files(d)
            wf = img2img_workflow(src, "a blue puppy", 0.6, mask_path=mask)
            self.assertTrue(is_img2img(wf))
            r = execute_placeholder(wf, Path(d, "out"))
            out = load_image_file(r["saved"][0])
            # 蒙版暗处（下半）原样保留红，亮处被混合改变
            i = ((out.height - 4) * out.width) * 3
            self.assertEqual(out.rgb[i:i + 3], bytes([200, 30, 30]))
            self.assertNotEqual(out.rgb[0:3], bytes([200, 30, 30]))
            meta = json.loads(Path(r["saved"][0]).with_suffix(".json")
                              .read_text(encoding="utf-8"))
            self.assertTrue(meta["img2img"]); self.assertEqual(meta["denoise"], 0.6)
            self.assertTrue(meta["placeholder"])

    def test_blend_denoise_zero_keeps_source(self):
        src, gen = solid(4, 4, (10, 20, 30)), solid(4, 4, (250, 250, 250))
        self.assertEqual(blend_images(src, gen, 0).rgb, src.rgb)
        self.assertEqual(blend_images(src, gen, 1).rgb, gen.rgb)

    def test_sampler_latent_optional_with_image(self):
        wf = img2img_workflow("/tmp/x.png", "p", 0.5)
        wf.remove_node("latent-1")
        self.assertTrue(wf.validate().ok, wf.validate().errors)

    def test_comfy_and_sd_payloads(self):
        with tempfile.TemporaryDirectory() as d:
            src, mask = self._files(d)
            wf = img2img_workflow(src, "a puppy", 0.55, mask_path=mask,
                                  controlnet_model="cn.safetensors",
                                  control_image=src, preprocessor="canny")
            wf.node("model-1").params["checkpoint"] = "sd.safetensors"
            classes = [v["class_type"] for v in to_comfy_api(wf).values()]
            for want in ("LoadImage", "LoadImageMask", "VAEEncodeForInpaint",
                         "ControlNetLoader", "ControlNetApplyAdvanced", "KSampler"):
                self.assertIn(want, classes)
            pay = to_sdwebui_payload(wf)
            self.assertEqual(pay["denoising_strength"], 0.55)
            self.assertTrue(pay["init_images"][0]); self.assertTrue(pay["mask"])
            arg = pay["alwayson_scripts"]["controlnet"]["args"][0]
            self.assertEqual((arg["module"], arg["model"]), ("canny", "cn.safetensors"))

    def test_controlnet_validation(self):
        with self.assertRaises(ValueError):
            img2img_workflow("/tmp/x.png", "p", 0.5,
                             controlnet_model="cn.safetensors",
                             preprocessor="bogus")
        wf2 = img2img_workflow("/tmp/x.png", "p", 0.5,
                               controlnet_model="cn.safetensors")
        wf2.node("controlnet-1").params.update(start_percent=0.8, end_percent=0.2)
        self.assertFalse(wf2.validate().ok)

    def test_templates_and_cli(self):
        names = [t["name"] for t in list_templates()]
        self.assertIn("图生图重绘", names); self.assertIn("ControlNet线稿", names)
        for name in ("图生图重绘", "ControlNet线稿"):
            self.assertTrue(load_template(name).validate().ok)
        with tempfile.TemporaryDirectory() as d:
            src, _ = self._files(d)
            out = Path(d, "wf.json")
            rc = cli_main(["img2img", str(src), "--out", str(out),
                           "--prompt", "a puppy", "--denoise", "0.5",
                           "--controlnet", "cn.safetensors",
                           "--preprocessor", "lineart"])
            self.assertEqual(rc, 0)
            wf = Workflow.load_json(out)
            self.assertTrue(is_img2img(wf)); self.assertTrue(wf.validate().ok)

if __name__ == "__main__":
    unittest.main()
