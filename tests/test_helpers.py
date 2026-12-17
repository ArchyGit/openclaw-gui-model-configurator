#!/usr/bin/env python3
"""Unit tests for the pure config helpers in openclaw_model_configurator.py."""

import copy
import sys
import unittest

sys.path.insert(0, __file__.rsplit("/", 2)[0]) if "/" in __file__ else sys.path.insert(0, ".")

from openclaw_model_configurator import (  # noqa: E402
    add_model, delete_model, find_model, get_default_model, get_providers,
    iter_models, model_ref, set_default_model, update_model,
)


def sample_cfg():
    return {
        "models": {
            "mode": "merge",
            "providers": {
                "prov-a": {
                    "baseUrl": "http://10.0.0.1:1234/v1",
                    "api": "openai-completions",
                    "models": [
                        {"id": "m1", "name": "m1", "input": ["text"],
                         "contextWindow": 32768, "maxTokens": 4096},
                        {"id": "m2", "name": "m2", "input": ["text", "image"],
                         "contextWindow": 200000, "maxTokens": 8192},
                    ],
                },
                "prov-b": {
                    "models": [
                        {"id": "solo", "input": ["text"], "contextWindow": 8192},
                    ],
                },
            },
        },
        "agents": {"defaults": {"model": "prov-a/m1"}},
    }


class HelpersTest(unittest.TestCase):
    def test_iter_models(self):
        cfg = sample_cfg()
        refs = sorted(model_ref(p, m["id"]) for p, _, m in iter_models(cfg))
        self.assertEqual(refs, ["prov-a/m1", "prov-a/m2", "prov-b/solo"])

    def test_get_set_default(self):
        cfg = sample_cfg()
        self.assertEqual(get_default_model(cfg), "prov-a/m1")
        set_default_model(cfg, "prov-a/m2")
        self.assertEqual(get_default_model(cfg), "prov-a/m2")
        # dict form also supported
        cfg["agents"]["defaults"]["model"] = {"primary": "prov-b/solo"}
        self.assertEqual(get_default_model(cfg), "prov-b/solo")

    def test_add_model(self):
        cfg = sample_cfg()
        prov = cfg["models"]["providers"]["prov-a"]
        add_model(cfg, "prov-a", prov, "m3", context_window=131072,
                  max_tokens=16384, input_types=("text", "image"), reasoning=True)
        pn, m = find_model(cfg, "prov-a/m3")
        self.assertEqual(pn, "prov-a")
        self.assertEqual(m["contextWindow"], 131072)
        self.assertEqual(m["maxTokens"], 16384)
        self.assertEqual(sorted(m["input"]), ["image", "text"])
        self.assertTrue(m["reasoning"])
        # duplicate rejected
        with self.assertRaises(ValueError):
            add_model(cfg, "prov-a", prov, "m3")

    def test_add_model_creates_provider_list(self):
        cfg = {"models": {"providers": {"empty": {}}}}
        prov = cfg["models"]["providers"]["empty"]
        add_model(cfg, "empty", prov, "x")
        self.assertEqual(len(prov["models"]), 1)

    def test_delete_model(self):
        cfg = sample_cfg()
        self.assertTrue(delete_model(cfg, "prov-a", "m1"))
        self.assertFalse(delete_model(cfg, "prov-a", "m1"))
        self.assertFalse(delete_model(cfg, "nope", "m1"))
        refs = [model_ref(p, m["id"]) for p, _, m in iter_models(cfg)]
        self.assertNotIn("prov-a/m1", refs)
        self.assertEqual(len(refs), 2)

    def test_update_model(self):
        cfg = sample_cfg()
        self.assertTrue(update_model(cfg, "prov-a", "m2", contextWindow=512000,
                                     input=["text"], reasoning=False, name="renamed"))
        pn, m = find_model(cfg, "prov-a/m2")
        self.assertEqual(m["contextWindow"], 512000)
        self.assertEqual(m["input"], ["text"])
        self.assertEqual(m["name"], "renamed")
        self.assertFalse(m["reasoning"])
        self.assertFalse(update_model(cfg, "prov-a", "missing", contextWindow=1))

    def test_find_model_bad_ref(self):
        cfg = sample_cfg()
        self.assertEqual(find_model(cfg, "noref"), (None, None))
        self.assertEqual(find_model(cfg, "prov-a/zzz"), (None, None))

    def test_malformed_config_tolerated(self):
        for cfg in ({}, {"models": {}}, {"models": {"providers": []}},
                    {"models": {"providers": {"p": {"models": "nope"}}}}):
            self.assertEqual(list(iter_models(cfg)), [])
            self.assertIsNone(get_default_model(cfg))

    def test_roundtrip_json(self):
        import json
        cfg = sample_cfg()
        before = copy.deepcopy(cfg)
        add_model(cfg, "prov-b", cfg["models"]["providers"]["prov-b"], "new",
                  context_window=65536)
        set_default_model(cfg, "prov-b/new")
        blob = json.dumps(cfg)
        cfg2 = json.loads(blob)
        self.assertEqual(get_default_model(cfg2), "prov-b/new")
        self.assertEqual(len(list(iter_models(cfg2))), 4)


if __name__ == "__main__":
    unittest.main()