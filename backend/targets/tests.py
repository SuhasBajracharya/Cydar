import json
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from agent.providers import provider_status, resolve
from targets.models import ProviderConfig

User = get_user_model()


class ProviderConfigTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="testuser", password="password123")
        self.client.login(username="testuser", password="password123")

    def test_provider_status_shows_providers(self):
        resp = self.client.get(reverse("providers-list"))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        ids = [p["id"] for p in data]
        self.assertIn("deepseek", ids)
        self.assertIn("openrouter", ids)
        self.assertIn("ollama", ids)
        self.assertIn("omniroute", ids)

    def test_omniroute_defaults_are_keyless_local(self):
        status = next(p for p in provider_status() if p["id"] == "omniroute")
        self.assertTrue(status["configured"])
        self.assertFalse(status["requires_key"])
        self.assertEqual(status["source"], "local")
        self.assertEqual(status["base_url"], "http://localhost:20128/v1")
        self.assertEqual(status["default_model"], "auto")
        self.assertFalse(status["has_key"])
        self.assertEqual(
            [m["id"] for m in status["endpoint_modes"]], ["local", "hosted"]
        )

        base_url, api_key, model_id, headers = resolve("omniroute")
        self.assertEqual(base_url, "http://localhost:20128/v1")
        self.assertEqual(api_key, "omniroute")
        self.assertEqual(model_id, "auto")
        self.assertEqual(headers, {})

        # Explicit route aliases pass through unchanged.
        _, _, model_id, _ = resolve("omniroute", "auto/fast")
        self.assertEqual(model_id, "auto/fast")

    def test_omniroute_cloud_override_from_database(self):
        ProviderConfig.objects.create(
            provider_id="omniroute",
            api_key="cloud-secret",
            base_url="https://cloud.example.com/v1",
        )
        base_url, api_key, model_id, _ = resolve("omniroute", "auto/coding")
        self.assertEqual(base_url, "https://cloud.example.com/v1")
        self.assertEqual(api_key, "cloud-secret")
        self.assertEqual(model_id, "auto/coding")

        status = next(p for p in provider_status() if p["id"] == "omniroute")
        self.assertTrue(status["has_key"])
        self.assertEqual(status["source"], "database")

    def test_blank_key_on_save_keeps_existing_key(self):
        ProviderConfig.objects.create(provider_id="openrouter", api_key="saved-key")
        url = reverse("provider-config", kwargs={"provider_id": "openrouter"})
        resp = self.client.put(
            url,
            data=json.dumps({"api_key": "", "base_url": "https://new.openrouter.ai/v1"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        config = ProviderConfig.objects.get(provider_id="openrouter")
        self.assertEqual(config.api_key, "saved-key")
        self.assertEqual(config.base_url, "https://new.openrouter.ai/v1")

    def test_provider_config_save_and_resolve(self):
        url = reverse("provider-config", kwargs={"provider_id": "openrouter"})
        resp = self.client.put(
            url,
            data=json.dumps({"api_key": "sk-or-v1-testkey123", "base_url": "https://custom.openrouter.ai/v1"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["provider_id"], "openrouter")
        self.assertTrue(data["has_key"])
        self.assertEqual(data["source"], "database")
        self.assertNotIn("api_key", data)  # Never return secrets!

        # Check DB
        config = ProviderConfig.objects.get(provider_id="openrouter")
        self.assertEqual(config.api_key, "sk-or-v1-testkey123")
        self.assertEqual(config.base_url, "https://custom.openrouter.ai/v1")

        # Check resolve() picks up the DB key
        base_url, api_key, model_id, headers = resolve("openrouter")
        self.assertEqual(api_key, "sk-or-v1-testkey123")
        self.assertEqual(base_url, "https://custom.openrouter.ai/v1")

        # Check provider_status() reflects database source
        status_list = provider_status()
        or_status = next(p for p in status_list if p["id"] == "openrouter")
        self.assertTrue(or_status["configured"])
        self.assertEqual(or_status["source"], "database")
        self.assertEqual(or_status["base_url"], "https://custom.openrouter.ai/v1")

    def test_provider_config_delete(self):
        ProviderConfig.objects.create(
            provider_id="openrouter",
            api_key="secret",
            base_url="https://custom.url",
        )
        url = reverse("provider-config", kwargs={"provider_id": "openrouter"})
        resp = self.client.delete(url)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["deleted"])
        self.assertFalse(ProviderConfig.objects.filter(provider_id="openrouter").exists())

    def test_unauthenticated_access_denied(self):
        self.client.logout()
        url = reverse("provider-config", kwargs={"provider_id": "openrouter"})
        resp = self.client.put(url, data=json.dumps({"api_key": "123"}), content_type="application/json")
        self.assertEqual(resp.status_code, 401)
