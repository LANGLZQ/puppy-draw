import base64, io, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from drawcore.core import (EndpointConfig, Workflow, apply_preset, default_workflow,
                           encode_bmp, encode_png, encode_ppm, execute_placeholder,
                           fetch_comfy_images, gallery, health_check,
                           placeholder_image, resize_nearest, resolve_prompt,
                           submit_comfy, submit_sdwebui, to_comfy_api,
                           to_sdwebui_payload)
from drawcore.cli import main as cli_main

class FakeResp:
    def __init__(self, body, status=200):
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.status = status
    def read(self): return self._body
    def __enter__(self): return self
    def __exit__(self, *a): return False

class TestWorkflow(unittest.TestCase):
    def test_default_valid_and_topo(self):
        wf = default_workflow("a puppy")
        v = wf.validate(); self.assertTrue(v.ok, v.errors)
        order = wf.topological_order()
        self.assertLess(order.index("prompt-1"), order.index("sampler-1"))
        self.assertLess(order.index("sampler-1"), order.index("save-1"))
        pos, neg = resolve_prompt(wf)
        self.assertIn("a puppy", pos); self.assertIn("photorealistic", pos)  # 均衡=写实
        self.assertIn("blurry", neg)

    def test_connect_type_mismatch_and_cycle_and_occupied(self):
        wf = default_workflow()
        with self.assertRaises(ValueError):  # TEXT 不能连 LATENT
            wf.connect("prompt-1", "text", "sampler-1", "latent")
        with self.assertRaises(ValueError):  # 已占用
            wf.connect("negative-1", "text", "sampler-1", "positive")
        wf2 = Workflow()
        a = wf2.add_node("style"); b = wf2.add_node("style")
        wf2.connect(a.id, "text", b.id, "text")
        with self.assertRaises(ValueError):  # 成环
            wf2.connect(b.id, "text", a.id, "text")
        self.assertEqual(len(wf2.edges), 1)  # 环边已回滚

    def test_validate_missing_and_bad_params(self):
        wf = Workflow()
        wf.add_node("sampler", node_id="s")
        wf.add_node("latent", params={"width": 100, "height": 30}, node_id="l")
        v = wf.validate(); self.assertFalse(v.ok)
        joined = "；".join(v.errors)
        self.assertIn("缺少必需连线", joined); self.assertIn("8 的倍数", joined)
        wf2 = default_workflow()
        wf2.node("sampler-1").params.update(steps=999, sampler="nope")
        self.assertFalse(wf2.validate().ok)

    def test_add_remove_auto_connect(self):
        wf = default_workflow()
        lora = wf.add_node("lora", params={"name": "x.safetensors"})
        wf.disconnect("sampler-1", "model")
        wf.auto_connect("model-1", lora.id)
        wf.auto_connect(lora.id, "sampler-1")
        self.assertTrue(wf.validate().ok, wf.validate().errors)
        wf.remove_node(lora.id)
        self.assertFalse(any(e.from_node == lora.id for e in wf.edges))
        with self.assertRaises(ValueError): wf.add_node("不存在的类型")

    def test_json_roundtrip_and_bad_format(self):
        with tempfile.TemporaryDirectory() as d:
            wf = default_workflow("一只小狗")
            path = wf.save_json(Path(d) / "wf.json")
            back = Workflow.load_json(path)
            self.assertEqual(back.to_dict(), wf.to_dict())
            with self.assertRaises(ValueError):
                Workflow.from_dict({"format": "other", "nodes": []})

    def test_presets(self):
        wf = apply_preset(default_workflow(), "快速预览")
        self.assertEqual(wf.node("latent-1").params["width"], 512)
        self.assertEqual(wf.node("sampler-1").params["steps"], 12)
        with self.assertRaises(ValueError): apply_preset(wf, "不存在")

class TestPlaceholder(unittest.TestCase):
    def test_deterministic_and_encoders(self):
        a = placeholder_image("puppy", 42, 256, 192)
        b = placeholder_image("puppy", 42, 256, 192)
        c = placeholder_image("puppy", 43, 256, 192)
        self.assertEqual(a.rgb, b.rgb); self.assertNotEqual(a.rgb, c.rgb)
        self.assertTrue(encode_png(a).startswith(b"\x89PNG"))
        self.assertTrue(encode_ppm(a).startswith(b"P6\n256 192"))
        self.assertTrue(encode_bmp(a).startswith(b"BM"))
        big = resize_nearest(a, 512, 384)
        self.assertEqual((big.width, big.height), (512, 384))

    def test_execute_end_to_end_and_gallery(self):
        with tempfile.TemporaryDirectory() as d:
            wf = apply_preset(default_workflow("a puppy"), "快速预览")
            wf.node("upscale-1").params["scale"] = 2.0
            result = execute_placeholder(wf, d)
            self.assertTrue(result["placeholder"])
            self.assertEqual(len(result["saved"]), 1)
            img = Path(result["saved"][0])
            self.assertTrue(img.exists() and img.stat().st_size > 1000)
            meta = json.loads(img.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertTrue(meta["placeholder"]); self.assertEqual(meta["width"], 1024)
            items = gallery(d)
            self.assertEqual(len(items), 1); self.assertTrue(items[0]["placeholder"])

    def test_execute_rejects_invalid(self):
        wf = Workflow(); wf.add_node("sampler", node_id="s")
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError): execute_placeholder(wf, d)

class TestEndpoints(unittest.TestCase):
    def _wf_with_ckpt(self):
        wf = default_workflow("a puppy")
        wf.node("model-1").params["checkpoint"] = "sd_xl_base_1.0.safetensors"
        return wf

    def test_comfy_api_shape(self):
        api = to_comfy_api(self._wf_with_ckpt())
        types = [n["class_type"] for n in api.values()]
        for t in ("CheckpointLoaderSimple", "CLIPTextEncode", "EmptyLatentImage",
                  "KSampler", "VAEDecode", "SaveImage"):
            self.assertIn(t, types)
        ks = next(n for n in api.values() if n["class_type"] == "KSampler")
        self.assertEqual(ks["inputs"]["steps"], 25)
        with self.assertRaises(ValueError):  # 没填 checkpoint 如实报错
            to_comfy_api(default_workflow())

    def test_sd_payload_shape(self):
        payload = to_sdwebui_payload(self._wf_with_ckpt())
        self.assertIn("a puppy", payload["prompt"])
        self.assertEqual(payload["sampler_name"], "DPM++ 2M Karras")
        self.assertEqual(payload["override_settings"]["sd_model_checkpoint"],
                         "sd_xl_base_1.0.safetensors")

    def test_health_and_submit_with_fake_http(self):
        calls = []
        def opener(req, timeout=None):
            calls.append((req.get_method(), req.full_url))
            if req.full_url.endswith("/queue"):
                return FakeResp({"queue_running": [], "queue_pending": [1]})
            if req.full_url.endswith("/prompt"):
                body = json.loads(req.data.decode())
                self.assertIn("prompt", body)
                return FakeResp({"prompt_id": "abc-123"})
            if "/history/" in req.full_url:
                return FakeResp({"abc-123": {"outputs": {"9": {"images": [
                    {"filename": "out.png", "subfolder": "", "type": "output"}]}}}})
            if "/view?" in req.full_url:
                return FakeResp(encode_png(placeholder_image("x", 1, 64, 64)))
            if req.full_url.endswith("/sdapi/v1/txt2img"):
                png = encode_png(placeholder_image("x", 1, 64, 64))
                return FakeResp({"images": [base64.b64encode(png).decode()], "info": "{}"})
            raise AssertionError(req.full_url)
        cfg = EndpointConfig("comfy", "http://127.0.0.1:8188")
        health = health_check(cfg, opener=opener)
        self.assertTrue(health["ok"]); self.assertIn("等待 1", health["detail"])
        pid = submit_comfy(self._wf_with_ckpt(), cfg, opener=opener)
        self.assertEqual(pid, "abc-123")
        with tempfile.TemporaryDirectory() as d:
            got = fetch_comfy_images(cfg, pid, d, opener=opener)
            self.assertTrue(got["done"] and Path(got["saved"][0]).exists())
            sd = submit_sdwebui(self._wf_with_ckpt(),
                                EndpointConfig("sdwebui", "http://127.0.0.1:7860"),
                                d, opener=opener)
            self.assertTrue(Path(sd["saved"][0]).exists())
        self.assertTrue(any(u.endswith("/prompt") for _, u in calls))

    def test_health_unreachable_is_honest(self):
        def boom(req, timeout=None): raise OSError("connection refused")
        result = health_check(EndpointConfig.default("comfy"), opener=boom)
        self.assertFalse(result["ok"]); self.assertIn("占位模式", result["detail"])
        with self.assertRaises(ValueError): EndpointConfig("comfy", "ftp://x")
        with self.assertRaises(ValueError): EndpointConfig("nope", "http://x")

    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            EndpointConfig("sdwebui", "http://127.0.0.1:7860/").save(path)
            cfg = EndpointConfig.load(path)
            self.assertEqual((cfg.kind, cfg.base_url), ("sdwebui", "http://127.0.0.1:7860"))

class TestCli(unittest.TestCase):
    def test_cli_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            wf_path = str(Path(d) / "wf.json")
            self.assertEqual(cli_main(["new", "--out", wf_path, "--prompt", "a puppy",
                                       "--preset", "快速预览"]), 0)
            self.assertEqual(cli_main(["validate", wf_path]), 0)
            self.assertEqual(cli_main(["show", wf_path]), 0)
            self.assertEqual(cli_main(["apply-preset", wf_path, "均衡"]), 0)
            self.assertEqual(cli_main(["sd-payload", wf_path]), 0)
            out = str(Path(d) / "outputs")
            self.assertEqual(cli_main(["run", wf_path, "--out-dir", out]), 0)
            self.assertTrue(list(Path(out).glob("*.png")))
            self.assertEqual(cli_main(["gallery", out]), 0)
            self.assertEqual(cli_main(["version"]), 0)
            self.assertEqual(cli_main(["nodes"]), 0)
            self.assertEqual(cli_main(["presets"]), 0)
            # comfy-json 没填 checkpoint 应失败而不是假装成功
            self.assertEqual(cli_main(["comfy-json", wf_path]), 1)

if __name__ == "__main__":
    unittest.main()
